"""Extract analysis inputs without loading the VOD packet list into memory."""

import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from fractions import Fraction

import av
import structlog


class SegmentError(ValueError):
    """Media metadata, requested range or extraction is invalid."""


def ranges(duration: int) -> list[tuple[int, int, int, int]]:
    if duration <= 0:
        raise SegmentError("expected positive media duration")
    return [(start, min(start + 300_000, duration), max(0, start - 20_000),
             min(duration, start + 320_000)) for start in range(0, duration, 300_000)]


def run(args: list[str]) -> str:
    result = subprocess.run(args, capture_output=True, encoding="utf-8", errors="replace")
    if result.returncode:
        raise SegmentError(result.stderr.strip() or "media command failed")
    return result.stdout


def sample_frames(media: Path, stage: Path, number: int, left: int, right: int) -> list[dict]:
    """Seek to each original timestamp, retaining the demuxer/index between seeks."""
    frames = [{"seek_ms": t, "path": f"{number}-{t}.jpg"} for t in range(left, right, 5000)]
    try:
        with av.open(str(media)) as container:
            stream = container.streams.video[0]
            if stream.format is None or stream.format.name != "yuv420p":
                raise SegmentError("use FFmpeg for non-standard colour formats")
            origin = Fraction(container.start_time or 0, av.time_base)
            encoder = av.CodecContext.create("mjpeg", "w")
            encoder.width, encoder.height = stream.width, stream.height
            encoder.pix_fmt = "yuvj420p"
            encoder.time_base = Fraction(1, 25)
            for ordinal, item in enumerate(frames):
                target = (origin + Fraction(item["seek_ms"], 1000)) / stream.time_base
                container.seek(int(target), stream=stream)
                frame = next((f for f in container.decode(stream)
                              if f.pts is not None and f.pts >= target), None)
                if frame is None:
                    raise SegmentError("missing timestamped frame")
                image = frame.reformat(format=encoder.pix_fmt)
                image.pts = ordinal
                image.time_base = encoder.time_base
                packets = encoder.encode(image)
                if len(packets) != 1:
                    raise SegmentError("JPEG encoder buffered a frame")
                (stage / item["path"]).write_bytes(bytes(packets[0]))
        return frames
    except (av.FFmpegError, ValueError, OverflowError) as exc:
        # Preserve the existing FFmpeg seek path for unsupported streams/codecs.
        structlog.get_logger().info("frame_sampling_fallback", segment=number, reason=str(exc))
        for item in frames:
            output = stage / item["path"]
            output.unlink(missing_ok=True)
            run(["ffmpeg", "-y", "-nostdin", "-v", "error", "-xerror", "-ss",
                 str(item["seek_ms"]/1000), "-i", str(media), "-map", "0:v:0",
                 "-frames:v", "1", "-update", "1", str(output)])
            if not output.is_file():
                raise SegmentError(f"no frame at requested VOD offset {item['seek_ms']} ms")
        return frames


def prepare_segments(media: Path, output: Path, index: int | None,
                     audio: list[int] | None) -> Path:
    media = media.resolve(strict=True)
    if output.exists():
        raise SegmentError("choose a new output directory")
    info = json.loads(run(["ffprobe", "-v", "error", "-show_entries",
                           "format=duration,start_time:stream=index,codec_type,start_time",
                           "-of", "json", str(media)]))
    try:
        duration = round(float(info["format"]["duration"]) * 1000)
        origin = float(info["format"].get("start_time", 0))
        streams = info["streams"]
        if any(abs(float(s.get("start_time", origin)) - origin) > 0.001 for s in streams
               if s["codec_type"] in {"audio", "video"}):
            raise SegmentError("unaligned stream start PTS: explicit alignment required")
    except (KeyError, ValueError, OverflowError) as error:
        raise SegmentError(f"unsupported media timing: {error}") from error
    plan = ranges(duration)
    available = [s["index"] for s in streams if s["codec_type"] == "audio"]
    tracks = available if audio is None else list(dict.fromkeys(audio))
    if set(tracks) - set(available) or not any(s["codec_type"] == "video" for s in streams):
        raise SegmentError("invalid audio selection or missing video")
    if index is not None and not 0 <= index < len(plan):
        raise SegmentError(f"segment index must be 0 through {len(plan)-1}")
    output.parent.mkdir(parents=True, exist_ok=True)
    records = []
    with TemporaryDirectory(dir=output.parent) as temp:
        stage = Path(temp) / "result"
        stage.mkdir()
        for number in (range(len(plan)) if index is None else [index]):
            core, end, left, right = plan[number]
            prefix = ["ffmpeg", "-nostdin", "-v", "error", "-xerror"]
            wavs = {}
            for track in tracks:
                name = f"{number}-track-{track}.wav"
                run(prefix + ["-ss", str(left / 1000), "-i", str(media), "-t",
                              str((right-left)/1000), "-map", f"0:{track}", "-ac", "1",
                              "-ar", "16000", "-c:a", "pcm_s16le", str(stage / name)])
                wavs[str(track)] = name
            frames = sample_frames(media, stage, number, left, right)
            records.append({"index": number, "core_ms": [core, end], "extract_ms": [left, right],
                            "audio": wavs, "frames": frames})
        (stage / "manifest.json").write_text(json.dumps({"source": str(media), "duration_ms": duration,
            "source_start_ms": round(origin*1000), "segment_count": len(plan), "segments": records},
            ensure_ascii=False, indent=2), encoding="utf-8")
        stage.rename(output)
    return output / "manifest.json"
