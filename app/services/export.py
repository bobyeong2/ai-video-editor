"""Render selected report intervals in source order and publish atomically."""

import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from app.media.segments import run
from app.services.captions import build_ass, build_srt
from app.services.subtitles_filter import filter_fragment
from app.services.transitions import fade_filters


def edit_decision_list(manifest: dict) -> str:
    """CMX 3600, 30 fps non-drop, source-relative timecode."""
    def tc(frame: int) -> str:
        seconds, frames = divmod(frame, 30)
        minutes, seconds = divmod(seconds, 60)
        hours, minutes = divmod(minutes, 60)
        return f"{hours:02}:{minutes:02}:{seconds:02}:{frames:02}"

    lines = ["TITLE: Highlight Studio", "FCM: NON-DROP FRAME", ""]
    cursor = 0
    for index, edit in enumerate(manifest["edits"], 1):
        start, end = ((edit[key] * 30 + 500) // 1000 for key in ("start_ms", "end_ms"))
        if end <= start:
            continue
        following = cursor + end - start
        track = "AA/V" if manifest.get("audio") else "V"
        lines.extend([f"{index:03}  SOURCE   {track:<5} C        {tc(start)} {tc(end)} {tc(cursor)} {tc(following)}",
                      f"* FROM CLIP NAME: {Path(manifest['source']).name}", ""])
        cursor = following
    return "\r\n".join(lines)


def probe(path: Path) -> dict:
    return json.loads(run(["ffprobe", "-v", "error", "-show_entries",
                           "format=duration:stream=index,codec_type,start_time,duration",
                           "-of", "json", str(path)]))


def verify(path: Path, expected_ms: int, audio: bool) -> None:
    info = probe(path)
    if abs(float(info["format"]["duration"]) * 1000 - expected_ms) > 100:
        raise ValueError(f"duration outside 100 ms tolerance: {path.name}")
    streams = info["streams"]
    if [s["codec_type"] for s in streams] != (["video", "audio"] if audio else ["video"]):
        raise ValueError(f"unexpected output streams: {path.name}")
    for stream in streams:
        start = float(stream["start_time"]) * 1000
        end = start + float(stream["duration"]) * 1000
        if abs(start) > 100 or abs(end - expected_ms) > 100:
            raise ValueError(f"stream timing outside tolerance: {path.name}")


def episode_boundaries(duration_ms: int, minutes: int, activity: list[int], joins: list[int]) -> list[int]:
    """Respect activity changes first, then prefer existing clip joins near target."""
    target = minutes * 60000
    limit = target + 50000
    cuts = []
    left = 0
    for right in [*sorted(set(activity)), duration_ms]:
        if right != duration_ms and (right-left < 10000 or duration_ms-right < 10000):
            continue
        span = right-left
        if span >= target + 60000:
            count = (span + limit - 1) // limit
            for remaining in range(count-1,0,-1):
                ideal = left + (right-left)//(remaining+1)
                low = max(left+10000, right-remaining*limit, ideal-60000)
                high = min(left+limit, ideal+60000)
                cut = min((p for p in joins if low<=p<=high),key=lambda p:abs(p-ideal),default=ideal)
                cuts.append(cut)
                left = cut
        if right != duration_ms:
            cuts.append(right)
        left = right
    return cuts


def episodes(stage: Path, duration_ms: int, minutes: int = 15, *, activity: tuple[int,...] = (),
             joins: tuple[int,...] = ()) -> list[dict]:
    cuts = episode_boundaries(duration_ms, minutes, list(activity), list(joins))
    if not cuts:
        return [{"file":"final.mp4","duration_ms":duration_ms}]
    listing = stage / "episodes.csv"
    times = ",".join(f"{cut / 1000:.3f}" for cut in cuts)
    run(["ffmpeg","-nostdin","-v","error","-xerror","-i",str(stage / "final.mp4"),
         "-map","0","-c","copy","-f","segment","-segment_times",times,
         "-segment_start_number","1","-reset_timestamps","1","-segment_format_options","movflags=+faststart",
         "-segment_list",str(listing),str(stage / "episode-%03d.mp4")])
    with listing.open(newline="",encoding="utf-8") as stream:
        rows = list(csv.reader(stream))
    if len(rows) != len(cuts)+1:
        raise ValueError("합본 분할 수가 예상과 다릅니다.")
    listing.unlink()
    return [{"file":Path(name).name,"duration_ms":round((float(end)-float(start))*1000)}
            for name,start,end in rows]


def export(report: Path, output: Path, ranks: list[int] | None = None,
           audio: list[int] | None = None, episode_minutes: int = 15,
           preserve_order: bool = False, utterances: list[dict] | None = None,
           corrections: list[dict] | None = None, burn_captions: bool = False) -> Path:
    data = json.loads(report.read_text(encoding="utf-8"))
    media = Path(data["source"]).resolve(strict=True)
    if output.exists():
        raise FileExistsError(f"choose a new export directory: {output}")
    info = probe(media)
    duration = round(float(info["format"]["duration"]) * 1000)
    available = [s["index"] for s in info["streams"] if s["codec_type"] == "audio"]
    tracks = available[:1] if audio is None else list(dict.fromkeys(audio))
    if set(tracks) - set(available):
        raise ValueError("selected stream is not an audio track")
    ranked = data["ranked"]
    chosen = list(range(1, len(ranked)+1)) if ranks is None else list(dict.fromkeys(ranks))
    if not chosen or any(not 1 <= rank <= len(ranked) for rank in chosen):
        raise ValueError("no valid candidate selection")
    edits = []
    for rank in chosen:
        row = ranked[rank-1]
        start, end = row["start_ms"], row["end_ms"]
        if type(start) is not int or type(end) is not int or not 0 <= start < end <= duration:
            raise ValueError(f"invalid interval for rank {rank}")
        edits.append(dict(rank=rank, start_ms=start, end_ms=end, name=row.get("name", "")))
    if not preserve_order:
        edits.sort(key=lambda e: (e["start_ms"], e["rank"]))
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as temp:
        stage = Path(temp) / "export"
        stage.mkdir()
        timeline = []
        cursor = 0
        fades = fade_filters(edits, data.get("activity_cuts", []))
        for i, edit in enumerate(edits, 1):
            length = edit["end_ms"] - edit["start_ms"]
            name = f"clip-{i:04d}.mp4"
            video_filter = ("fps=30,scale=1920:1080:force_original_aspect_ratio=decrease,"
                             "pad=1920:1080:(ow-iw)/2:(oh-ih)/2,setsar=1")
            if utterances and burn_captions:
                ass = build_ass(utterances, edit["start_ms"], edit["end_ms"], corrections)
                if "Dialogue:" in ass:
                    ass_path = stage / f"clip-{i:04d}.ass"
                    ass_path.write_text(ass, encoding="utf-8")
                    video_filter += "," + filter_fragment(ass_path)
            if fades[i - 1]:
                video_filter += "," + fades[i - 1]
            args = ["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-ss",
                    str(edit["start_ms"]/1000), "-i", str(media), "-t", str(length/1000),
                    "-map", "0:v:0", "-vf", video_filter, "-c:v", "libx264",
                    "-preset", "veryfast", "-pix_fmt", "yuv420p"]
            if len(tracks) > 1:
                mix = "".join(f"[0:{track}]" for track in tracks)
                args += ["-filter_complex", f"{mix}amix=inputs={len(tracks)}:duration=longest[a]", "-map", "[a]"]
            elif tracks:
                args += ["-map", f"0:{tracks[0]}"]
            if tracks:
                args += ["-c:a", "aac", "-ar", "48000", "-ac", "2"]
            run([*args, "-movflags", "+faststart", str(stage / name)])
            verify(stage / name, length, bool(tracks))
            edit.update(file=name, timeline_start_ms=cursor, timeline_end_ms=cursor+length)
            cursor += length
            timeline.extend([f"file '{name}'", f"duration {length/1000:.3f}"])
        listing = stage / "concat.txt"
        listing.write_text("\n".join(timeline), encoding="ascii")
        run(["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-f", "concat", "-safe", "1",
             "-i", str(listing), "-c:v", "copy",
             *(["-af", "aresample=async=1:first_pts=0", "-c:a", "aac"] if tracks and len(edits)>1
               else ["-c:a", "copy"]),
             "-movflags", "+faststart", str(stage / "final.mp4")])
        verify(stage / "final.mp4", cursor, bool(tracks))
        listing.unlink()
        if utterances:
            srt = build_srt(utterances, edits, corrections)
            if srt:
                (stage / "final.srt").write_text(srt, encoding="utf-8")
        # Source time omitted from the montage contributes zero to its clock.
        activity = tuple(sum(max(0,min(cut,e["end_ms"])-e["start_ms"]) for e in edits)
                         for cut in data.get("activity_cuts", []))
        (stage / "edits.json").write_text(json.dumps({"source": str(media), "audio": tracks,
            "edits": edits, "episode_minutes":episode_minutes, "captions": bool(utterances),
            "episodes":episodes(stage,cursor,episode_minutes,activity=tuple(c for c in activity if 0<c<cursor),
                                joins=tuple(e["timeline_start_ms"] for e in edits))}, ensure_ascii=False, indent=2), encoding="utf-8")
        with (stage / "edits.csv").open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(edits[0]))
            writer.writeheader()
            writer.writerows(edits)
        stage.rename(output)
    return output / "final.mp4"
