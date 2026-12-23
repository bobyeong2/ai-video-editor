"""Estimate the two broadcast transitions and remux the original timeline."""
import csv
from collections.abc import Callable
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from app.media.segments import SegmentError


def transitions(windows: list[dict], duration: int) -> list[int]:
    """Find a sustained active middle stretch between quieter bookends."""
    if not windows or windows[0]["start_ms"] != 0 or windows[-1]["end_ms"] != duration:
        return []
    # Aggregate into 30-second blocks so isolated camera cuts carry less weight.
    blocks = []
    for offset in range(0, len(windows), 6):
        chunk = windows[offset:offset + 6]
        scores = [w["frame_change_norm"] for w in chunk if w.get("frame_change_norm") is not None]
        if not scores:
            return []
        blocks.append((chunk[0]["start_ms"], sum(scores) / len(scores)))
    if len(blocks) < 6:
        return []
    mean = sum(score for _, score in blocks) / len(blocks)
    # Maximum excess motion over a contiguous interior interval, in linear time.
    prefix = [0.0]
    for _, score in blocks:
        prefix.append(prefix[-1] + score - mean)
    left = 2
    best = (0.0, 0, 0)
    for end in range(4, len(blocks) - 1):
        if prefix[end - 2] < prefix[left]:
            left = end - 2
        best = max(best, (prefix[end] - prefix[left], left, end))
    _, left, end = best
    if not end:
        return []
    middle = (prefix[end] - prefix[left]) / (end - left)
    sides = max(prefix[left] / left, (prefix[-1] - prefix[end]) / (len(blocks) - end))
    return [blocks[left][0], blocks[end][0]] if middle - sides >= 0.15 else []


def generate(video: Path, path: Path, windows: list[dict], duration: int,
             progress: Callable[[int], None] | None = None) -> list[dict]:
    cuts = transitions(windows, duration)
    if not cuts:
        return []
    output = path / "export"
    output.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=path) as tmp:
        stage = Path(tmp)
        listing = stage / "parts.csv"
        telemetry = stage / "progress.txt"
        command = ["ffmpeg", "-nostdin", "-v", "error", "-xerror",
             "-progress", str(telemetry), "-nostats", "-i", str(video),
             "-map", "0:v:0", "-map", "0:a?", "-c", "copy", "-f", "segment",
             "-segment_times", ",".join(str(t / 1000) for t in cuts),
             "-reset_timestamps", "1", "-segment_list", str(listing),
             "-segment_format_options", "movflags=+faststart", str(stage / "part-%d.mp4")]
        if progress:
            progress(0)
        with subprocess.Popen(command, stderr=subprocess.PIPE) as process:
            position = last = 0
            while True:
                if (path / "cancel").exists():
                    process.kill()
                    process.communicate()
                    raise InterruptedError("취소됨")
                try:
                    _, error = process.communicate(timeout=1)
                    break
                except subprocess.TimeoutExpired:
                    if progress and telemetry.exists():
                        with telemetry.open("rb") as stream:
                            stream.seek(position)
                            for line in stream:
                                if not line.endswith(b"\n"):
                                    break
                                position += len(line)
                                key, _, value = line.strip().partition(b"=")
                                if key == b"out_time_us" and value.isdigit():
                                    percent = min(99, int(value) // (duration * 10))
                                    if percent > last:
                                        last = percent
                                        progress(percent)
            if process.returncode:
                raise SegmentError(error.decode(errors="replace")[-500:])
        with listing.open(encoding="utf-8", newline="") as stream:
            rows = list(csv.reader(stream))
        if len(rows) != 3:
            raise ValueError("키프레임 경계에서 방송을 세 파트로 분리하지 못했습니다.")
        parts = []
        for index, (kind, row) in enumerate(zip(("opening", "game", "closing"), rows)):
            filename = kind + ".mp4"
            (stage / f"part-{index}.mp4").replace(output / filename)
            parts.append({"group": kind, "file": filename, "start_ms": round(float(row[1])*1000),
                          "end_ms": round(float(row[2])*1000)})
        return parts
