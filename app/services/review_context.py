"""Build review evidence on the selected export's playback clock."""
import json
from collections.abc import Callable
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

from app.media.segments import run
from app.stt import Whisper


def context(parent: Path, target: Path, duration: int, notes: str,
            check_cancelled: Callable[[], None] = lambda: None) -> str:
    manifest = json.loads((parent / "export" / "edits.json").read_text(encoding="utf-8"))
    task = json.loads((parent / "task.json").read_text(encoding="utf-8"))
    left = 0
    for edit in manifest["edits"]:
        if edit["file"] == target.name:
            left = edit["timeline_start_ms"]
            break
    else:
        if target.name != "final.mp4":
            for episode in manifest["episodes"]:
                if episode["file"] == target.name:
                    break
                left += episode["duration_ms"]
            else:
                raise ValueError("선택한 편의 위치를 찾지 못했습니다.")
    rows = []
    if task.get("parent"):
        transcript = parent.parent / str(UUID(task["parent"])) / "transcripts.json"
        if transcript.is_file():
            rows = json.loads(transcript.read_text(encoding="utf-8"))["utterances"]
    timeline, dialogue = [], []
    audio = manifest.get("audio", [])
    missing: list[tuple[int, int]] = []
    for edit in manifest["edits"]:
        begin = max(left, edit["timeline_start_ms"])
        end = min(left + duration, edit["timeline_end_ms"])
        if end <= begin:
            continue
        origin = edit["start_ms"] + begin - edit["timeline_start_ms"]
        timeline.append({"start_ms":begin-left, "end_ms":end-left, "name":edit.get("name","")})
        check_cancelled()
        relevant = [r for r in rows if r["track"] in audio and r["end_ms"] > origin
                    and r["start_ms"] < origin + end - begin]
        complete = [r for r in relevant if origin <= r["start_ms"] < r["end_ms"] <= origin + end - begin]
        if audio and (len(complete) != len(relevant) or set(audio) != {r["track"] for r in complete}):
            missing.append((begin-left, end-left))
            continue
        cursor = begin-left
        for row in sorted(complete,key=lambda r:r["start_ms"]):
            first = begin-left+row["start_ms"]-origin
            last = begin-left+row["end_ms"]-origin
            if first-cursor >= 30000:
                missing.append((cursor,first))
            dialogue.append([first,last,row["text"]])
            cursor = max(cursor,last)
        if audio and end-left-cursor >= 30000:
            missing.append((cursor,end-left))
    reused = len(dialogue)
    if missing:
        recognizer = Whisper("small", "cpu")
        with TemporaryDirectory(dir=parent) as tmp:
            wav = Path(tmp) / "review.wav"
            for at,limit in ((at,min(at+300000,last)) for first,last in missing for at in range(first,last,300000)):
                check_cancelled()
                run(["ffmpeg","-nostdin","-v","error","-y","-ss",str(at/1000),"-i",str(target),
                     "-t",str((limit-at)/1000),"-map","0:a:0","-ac","1","-ar","16000",str(wav)])
                check_cancelled()
                for first,last,text in recognizer.recognize(wav):
                    start, stop = at+round(first*1000), min(limit,at+round(last*1000))
                    if start < stop:
                        dialogue.append([start,stop,text])
    check_cancelled()
    return json.dumps({"timeline":timeline,"dialogue":sorted(dialogue),"user_notes":notes,
                       "coverage":{"reused":reused,"supplemented":len(dialogue)-reused,
                                   "checked_ms":sum(b-a for a,b in missing)}},ensure_ascii=False)
