"""Persistent local job spool. API processes enqueue; independent workers claim jobs."""
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from filelock import FileLock, Timeout
from pydantic import BaseModel, Field

from app import web_media as media
from app.web_media import folder, publish, read, source

router = APIRouter(prefix="/api/media/{media_id}/jobs")


class Interval(BaseModel):
    name: str = Field(default="", max_length=120)
    start_ms: int = Field(ge=0)
    end_ms: int = Field(gt=0)


class Task(BaseModel):
    kind: Literal["analysis", "export", "evaluate", "review", "split"]
    skip_intro_ms: int = Field(default=0, ge=0)
    episode_minutes: int = Field(default=15, ge=10, le=240)
    fraction: float = Field(default=.2, gt=0, le=1)
    index: int | None = Field(default=None, ge=0)
    audio: list[int] | None = None
    stt: bool = False
    model: Literal["tiny", "base", "small", "medium", "large-v3"] = "small"
    device: Literal["auto", "cpu", "cuda"] = "auto"
    parent: UUID | None = None
    intervals: list[Interval] = Field(default_factory=list)
    scope: Interval | None = None
    consent: bool = False
    provider_model: str = Field(default="", max_length=120)
    provider: Literal["openai", "gemini"] = "gemini"
    third_party_consent: bool = False
    budget: int = Field(default=0, ge=0)
    estimate: int = Field(default=0, ge=0)
    clip_number: int = Field(default=1, ge=1)
    review_file: str | None = Field(default=None, max_length=80)
    transcript: str = Field(default="", max_length=100000)
    burn_captions: bool = False


def review_input(parent: Path, task: Task) -> tuple[Path, int, int]:
    output = parent / "export"
    manifest = read(output / "edits.json")
    edits = manifest["edits"]
    name = task.review_file or f"clip-{task.clip_number:04d}.mp4"
    for edit in edits:
        if name == edit["file"]:
            return output / name, edit["start_ms"], edit["end_ms"]
    if name == "final.mp4" and edits:
        return output / name, 0, edits[-1]["timeline_end_ms"]
    for episode in manifest.get("episodes", []):
        if name == episode["file"]:
            return output / name, 0, episode["duration_ms"]
    raise ValueError("이 합본 작업에 속한 검수 영상을 선택하세요.")


def job_dir(media_id: UUID, job_id: UUID) -> Path:
    path = folder(media_id) / "jobs" / str(job_id)
    if not (path / "state.json").exists():
        raise HTTPException(404, "작업을 찾을 수 없습니다.")
    return path


@router.post("", status_code=202)
@media.catalog_action
def enqueue(media_id: UUID, task: Task) -> dict:
    directory = folder(media_id)
    info = read(directory / "ready.json") if (directory / "ready.json").exists() else {}
    if not info:
        raise HTTPException(409, "영상 등록을 완료하세요.")
    if task.audio and set(task.audio) - set(info["audio"]):
        raise HTTPException(422, "오디오 트랙 번호를 확인하세요.")
    for interval in [*task.intervals, *([task.scope] if task.scope else [])]:
        if not interval.start_ms < interval.end_ms <= info["duration_ms"]:
            raise HTTPException(422, "영상 범위를 벗어난 편집점입니다.")
    if task.kind == "export" and not task.intervals:
        raise HTTPException(422, "내보낼 구간을 선택하세요.")
    if task.kind == "export" and task.parent:
        parent = job_dir(media_id, task.parent)
        if read(parent / "state.json")["status"] != "done":
            raise HTTPException(409, "완료된 분석을 선택하세요.")
        if read(parent / "task.json")["kind"] != "analysis":
            raise HTTPException(422, "연결할 작업 종류가 다릅니다.")
    if task.kind == "export":
        from app.access import identity
        if identity.get()[2] == "editor":
            wanted = [(i.name, i.start_ms, i.end_ms) for i in task.intervals]
            approved = media.approved_composition(media_id, task.parent)
            if approved is None or [(r["name"], r["start_ms"], r["end_ms"]) for r in approved] != wanted:
                raise HTTPException(403, "검토자의 승인을 받은 구성만 합본으로 만들 수 있습니다. "
                                         "먼저 구성을 저장하고 검토를 요청하세요.")
    if task.kind in {"review", "evaluate", "split"}:
        if not task.parent:
            raise HTTPException(422, "원본 작업을 선택하세요.")
        parent = job_dir(media_id, task.parent)
        if read(parent / "state.json")["status"] != "done":
            raise HTTPException(409, "완료된 작업을 선택하세요.")
        needed = "export" if task.kind == "review" else "analysis"
        if read(parent / "task.json")["kind"] != needed:
            raise HTTPException(422, "연결할 작업 종류가 다릅니다.")
        if task.kind == "split" and read(parent / "task.json").get("index") is not None:
            raise HTTPException(422, "전체 영상 분석 결과가 필요합니다.")
    if task.kind == "review" and not (task.consent and task.provider_model and task.estimate > 0):
        raise HTTPException(422, "외부 전송 동의, 모델명 및 예상 비용이 필요합니다.")
    if task.kind == "review" and (not task.third_party_consent or task.estimate > task.budget):
        raise HTTPException(422, "제3자 음성·대사 전송 권한 및 예산을 확인하세요.")
    if task.index is not None and task.index * 300000 >= info["duration_ms"]:
        raise HTTPException(422, "영상 범위를 벗어난 구간 번호입니다.")
    if task.kind == "review":
        try:
            target, _, _ = review_input(parent, task)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        if not target.is_file():
            raise HTTPException(409, "선택한 결과 영상이 없습니다.")
    if task.kind == "evaluate" and not task.scope:
        raise HTTPException(422, "평가 범위를 지정하세요.")
    path = directory / "jobs" / str(uuid4())
    path.mkdir(parents=True)
    if task.kind == "review":
        from app.access import identity
        user, org, _ = identity.get()
        publish(path / "consent.json", {"actor":user,"org":org,"time":int(time.time()),
                "provider":task.provider,"model":task.provider_model,"file":target.name,
                "parent":str(task.parent),"transfer":task.consent,"third_party":task.third_party_consent})
    from app.access import identity
    actor, org, _ = identity.get()
    publish(path / "task.json", {**task.model_dump(mode="json"), "org_id":org, "created_by":actor})
    publish(path / "state.json", {"status": "queued"})
    return {"id": path.name}


@router.get("")
@media.catalog_action
def jobs(media_id: UUID) -> list[dict]:
    aliases = folder(media_id) / "result-folders.json"
    folder_names = read(aliases) if aliases.exists() else {}
    paths = (folder(media_id) / "jobs").glob("*/state.json")
    result = []
    for path in sorted(paths, key=lambda p: p.stat().st_mtime, reverse=True):
        task = read(path.parent / "task.json")
        row = {"id": path.parent.name, "kind": task["kind"], **read(path)}
        if task["kind"] == "analysis":
            row["partial"] = task.get("index") is not None
            row["created"] = (path.parent / "task.json").stat().st_mtime
        if task["kind"] == "review" and row["status"] == "done":
            row["parent"] = task.get("parent")
            row["review_target"] = task.get("review_file") or f"clip-{task.get('clip_number', 1):04d}.mp4"
            row["created"] = path.stat().st_mtime
        from app.access import identity
        if identity.get()[2] == "viewer" and (task["kind"] != "export" or row["status"] != "done"):
            continue
        if task.get("compilation"):
            row["compilation"] = task["compilation"]
        if task["kind"] == "export" and row["status"] == "done":
            manifest = path.parent / "export" / "edits.json"
            if manifest.is_file():
                output = read(manifest)
                edits = output["edits"]
                row["episodes"] = output.get("episodes") or [{"file":"final.mp4"}]
                labels = path.parent / "display.json"
                row["labels"] = read(labels) if labels.exists() else {}
                row["folder_names"] = folder_names
                row.update(duration_ms=edits[-1]["timeline_end_ms"] if edits else 0,
                           clips=len(edits), auto_fraction=task["fraction"] if not task["intervals"] else None)
        result.append(row)
    return result


class DisplayLabel(BaseModel):
    name: str = Field(min_length=1,max_length=120)
    category: str = Field(min_length=1,max_length=80)


class FolderLabel(BaseModel):
    key: str = Field(min_length=1,max_length=250)
    name: str = Field(min_length=1,max_length=120,pattern=r"\S")


@router.put("/folders")
@media.catalog_action
def rename_folder(media_id: UUID, data: FolderLabel) -> dict:
    file = folder(media_id) / "result-folders.json"
    aliases = read(file) if file.exists() else {}
    aliases[data.key] = data.name.strip()
    publish(file,aliases)
    return {"name":aliases[data.key]}


@router.put("/{job_id}/episodes/{filename}")
@media.catalog_action
def label_episode(media_id: UUID, job_id: UUID, filename: str, data: DisplayLabel) -> dict:
    path = job_dir(media_id,job_id)
    if read(path/"state.json")["status"] != "done" or read(path/"task.json")["kind"] != "export":
        raise HTTPException(409,"완료된 합본만 수정할 수 있습니다.")
    manifest = read(path/"export"/"edits.json")
    if filename not in {r["file"] for r in manifest.get("episodes") or [{"file":"final.mp4"}]}:
        raise HTTPException(404)
    file = path/"display.json"
    labels = read(file) if file.exists() else {}
    labels[filename] = data.model_dump()
    publish(file,labels)
    return labels[filename]


@router.post("/{job_id}/retry")
@media.catalog_action
def retry(media_id: UUID, job_id: UUID) -> dict:
    path = job_dir(media_id, job_id)
    try:
        with FileLock(str(path / "worker.lock"), timeout=0):
            if read(path / "state.json")["status"] == "done" or read(path / "task.json")["kind"] == "review":
                raise HTTPException(409, "완료 또는 외부 리뷰 작업은 재처리하지 않습니다.")
            (path / "cancel").unlink(missing_ok=True)
            publish(path / "state.json", {"status": "queued"})
    except Timeout as exc:
        raise HTTPException(409, "워커가 실행 중입니다.") from exc
    return {"id": path.name}


@router.post("/{job_id}/cancel")
@media.catalog_action
def cancel(media_id: UUID, job_id: UUID) -> dict:
    path = job_dir(media_id, job_id)
    (path / "cancel").touch()
    try:
        with FileLock(str(path / "worker.lock"), timeout=0):
            if read(path / "state.json")["status"] == "queued":
                publish(path / "state.json", {"status":"cancelled"})
    except Timeout:
        pass  # Running workers observe the marker at a checkpoint.
    return {"id": path.name}


@router.delete("/{job_id}")
@media.catalog_action
def delete_job(media_id: UUID, job_id: UUID) -> dict:
    path = folder(media_id) / "jobs" / str(job_id)
    trash = media.ROOT / ".deleted" / f"{media_id}-{job_id}"
    if not trash.exists():
        job_dir(media_id, job_id)
        if read(path / "state.json")["status"] not in {"done","failed","cancelled"}:
            raise HTTPException(409, "작업이 끝나거나 취소된 후 삭제하세요.")
        for state in path.parent.glob("*/state.json"):
            if read(state)["status"] != "done" and read(state.parent / "task.json").get("parent") == str(job_id):
                raise HTTPException(409, "이 결과를 사용하는 작업을 먼저 완료하거나 삭제하세요.")
        media.check_idle(path)
    media.remove_managed(path, trash)
    return {"deleted": str(job_id)}


@router.get("/{job_id}/files/{name}", response_model=None)
def artifact(media_id: UUID, job_id: UUID, name: str, download: bool = False) -> FileResponse | JSONResponse:
    path = job_dir(media_id, job_id)
    if name == "review.pdf":
        if read(path / "task.json")["kind"] != "review" or read(path / "state.json")["status"] != "done":
            raise HTTPException(404)
        pdf = path / "review-v4.pdf"
        with FileLock(str(path / "review-pdf.lock")):
            if not pdf.is_file():
                pending = path / "review.pending.pdf"
                try:
                    subprocess.run([sys.executable, "-m", "app.services.review_pdf", str(path), str(pending)],
                                   check=True, timeout=60, env={**os.environ, "QT_QPA_PLATFORM":"offscreen"})
                    pending.replace(pdf)
                finally:
                    pending.unlink(missing_ok=True)
        return FileResponse(pdf, filename=f"review-{job_id}.pdf", media_type="application/pdf",
                            content_disposition_type="attachment" if download else "inline")
    if name == "timeline.edl":
        manifest = path / "export" / "edits.json"
        if not manifest.is_file():
            raise HTTPException(404)
        from app.services.export import edit_decision_list
        return PlainTextResponse(edit_decision_list(read(manifest)),
                                 headers={"Content-Disposition": 'attachment; filename="timeline.edl"'})
    if not re.fullmatch(r"result\.json|report\.json|candidates\.json|signals\.json|transcripts\.json|(final|opening|game|closing)\.mp4|(clip|episode)-\d+\.mp4|edits\.(json|csv)|final\.srt", name):
        raise HTTPException(404)
    file = path / name if name in {"result.json", "report.json", "candidates.json", "signals.json", "transcripts.json"} else path / "export" / name
    if not file.is_file():
        raise HTTPException(404)
    if name.endswith(".json"):
        data = read(file)
        if "source" in data:
            data["source"] = str(media_id)
        headers = {"Content-Disposition": f'attachment; filename="{name}"'} if download else {}
        return JSONResponse(data, headers=headers)
    return FileResponse(file, filename=name,
                        content_disposition_type="attachment" if download else "inline")


@router.get("/{job_id}/chapters")
def chapters(media_id: UUID, job_id: UUID) -> list[dict]:
    from app.services.broadcast_parts import transitions
    from app.services.chapters import outline
    directory = job_dir(media_id, job_id)
    if not (directory / "signals.json").exists() or read(directory / "task.json")["kind"] != "analysis":
        raise HTTPException(409, "완료된 영상 분석이 필요합니다.")
    duration = read(folder(media_id) / "ready.json")["duration_ms"]
    cuts = transitions(read(directory / "signals.json")["windows"], duration)
    transcript = directory / "transcripts.json"
    rows = read(transcript)["utterances"] if transcript.exists() else []
    return outline(rows, cuts, duration)


@router.get("/{job_id}/length-recommendation")
def length_recommendation(media_id: UUID, job_id: UUID) -> dict:
    from app.services.broadcast_parts import transitions
    from app.services.chapters import activity_boundaries
    from app.services.length_tier import recommend
    directory = job_dir(media_id, job_id)
    task = read(directory / "task.json")
    if (task["kind"] != "analysis" or read(directory / "state.json")["status"] != "done"
            or not (directory / "result.json").is_file()):
        raise HTTPException(409, "완료된 영상 분석이 필요합니다.")
    if task.get("index") is not None:
        raise HTTPException(409, "전체 영상 분석 결과가 필요합니다.")
    duration = read(folder(media_id) / "ready.json")["duration_ms"]
    windows = read(directory / "signals.json")["windows"]
    edges = transitions(windows, duration)
    transcript = directory / "transcripts.json"
    rows = read(transcript)["utterances"] if transcript.exists() else []
    activity_cuts = activity_boundaries(rows, windows, edges, duration)
    ranked = read(directory / "result.json")["ranked"]
    result = recommend(ranked, activity_cuts, duration)
    return {"tier": result.tier, "target_ms": result.target_ms,
            "clips": [{"start_ms": start, "end_ms": end} for start, end in result.clips],
            "activity_count": result.activity_count, "reason": result.reason}


def split_progress(path: Path, percent: int) -> None:
    publish(path / "state.json", {"status": "running", "phase": "split", "percent": percent})


def _job_hotwords(path: Path) -> list[str]:
    from app.services.glossary import load_corrections

    org = read(path / "task.json").get("org_id")
    if not org:
        return []
    corrections = load_corrections(Path("storage/glossary") / f"{org}.json")
    return [entry["replacement"] for entry in corrections]


def run_analysis(path: Path, directory: Path, task: Task) -> dict:
    import sqlite3
    from contextlib import closing
    from app.media.segments import prepare_segments, ranges
    from app.candidates import shortlist
    from app.services.analysis import analyze
    from app.signals import extract, normalize
    from app.stt import Whisper, transcribe

    video = source(directory).resolve()
    duration = read(directory / "ready.json")["duration_ms"]
    indices = range(len(ranges(duration))) if task.index is None else [task.index]
    model = Whisper(task.model, task.device, hotwords=_job_hotwords(path)) if task.stt else None
    windows = []
    concurrency = int(os.environ.get("STUDIO_SEGMENT_WORKERS", "2"))
    if not 1 <= concurrency <= 4:
        raise ValueError("STUDIO_SEGMENT_WORKERS must be 1 through 4")

    def check_cancelled() -> None:
        if (path / "cancel").exists():
            raise InterruptedError("취소됨")

    def prepare(index: int) -> Path:
        check_cancelled()
        chunk = path / f"segment-{index}"
        manifest = chunk / "manifest.json"
        if not manifest.exists():
            prepare_segments(video, chunk, index, task.audio)
        check_cancelled()
        signals = chunk / "signals.json"
        if not signals.exists():
            extract(manifest, signals)
        return manifest

    # Only the coordinator writes job state, uses Whisper, and aggregates windows.
    # Limit queued work as well as active threads: don't enqueue an entire VOD.
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        pending = {i: pool.submit(prepare, i) for i in indices[:concurrency]}
        for done, index in enumerate(indices):
            check_cancelled()
            publish(path / "state.json", {"status":"running","segment":index,"done":done,"total":len(indices)})
            manifest = pending.pop(index).result()
            check_cancelled()
            following = done + concurrency
            if following < len(indices):
                next_index = indices[following]
                pending[next_index] = pool.submit(prepare, next_index)
            marker = manifest.parent / "stt.done"
            if model and not marker.exists():
                transcribe(manifest, path / "stt.sqlite3", model)
                marker.touch()
            windows.extend(read(manifest.parent / "signals.json")["windows"])
    publish(path / "state.json", {"status": "running", "phase": "report"})
    if (path / "cancel").exists():
        raise InterruptedError("취소됨")
    normalize(windows, "frame_change")
    for track in {key for w in windows for key in w["audio"]}:
        series = [w["audio"][track] for w in windows if track in w["audio"]]
        for field in ("rms", "vad_density"):
            normalize(series, field)
    publish(path / "signals.json", {"source":str(video),"windows":windows})
    publish(path / "candidates.json", {"source":str(video), **shortlist(windows, task.fraction)})
    report = analyze(path / "signals.json", manifest, path / "analysis", task.fraction)
    data = read(report)
    publish(path / "report.json", data)
    if model:
        with closing(sqlite3.connect(path / "stt.sqlite3")) as db:
            db.row_factory = sqlite3.Row
            rows = db.execute("SELECT start_ms,end_ms,track,text FROM segment_transcripts ORDER BY start_ms")
            publish(path / "transcripts.json", {"utterances":[dict(row) for row in rows]})
    result = {"ranked":data["ranked"], "hours":data["hours"], "transcribed":bool(model)}
    if task.index is None:
        from app.media.segments import SegmentError
        from app.services.broadcast_parts import generate
        check_cancelled()
        try:
            result["parts"] = generate(video, path, windows, duration, lambda p: split_progress(path, p))
        except InterruptedError:
            raise
        except (SegmentError, OSError, ValueError) as exc:
            result["parts_error"] = str(exc)[:500]
        check_cancelled()
    else:
        result["partial"] = True
    return result


def execute(path: Path, task: Task) -> dict:
    directory = path.parent.parent
    if task.kind == "analysis":
        return run_analysis(path, directory, task)
    video = str(source(directory).resolve())
    intervals = [i.model_dump() for i in task.intervals]
    if task.kind == "export":
        from app.services.export import export
        activity_cuts = []
        utterances = corrections = None
        if task.parent:
            # Activity-aware fades and episode splits need the parent analysis's
            # broadcast-part boundaries. Captions are a default deliverable, not an
            # opt-in: whenever the parent has a transcript, always include it.
            from app.services.broadcast_parts import transitions
            from app.services.chapters import activity_boundaries

            windows = read(path.parent / str(task.parent) / "signals.json")["windows"]
            duration = read(directory / "ready.json")["duration_ms"]
            edges = transitions(windows, duration)
            transcript = path.parent / str(task.parent) / "transcripts.json"
            rows = read(transcript)["utterances"] if transcript.is_file() else []
            activity_cuts = activity_boundaries(rows, windows, edges, duration)
            if rows:
                utterances = rows
                from app.services.glossary import load_corrections
                org = read(path / "task.json").get("org_id")
                if org:
                    corrections = load_corrections(Path("storage/glossary") / f"{org}.json")
        publish(path / "report.json", {"source":video, "ranked":intervals,"activity_cuts":activity_cuts})
        if not (path / "export" / "final.mp4").exists():
            export(path / "report.json", path / "export", audio=task.audio,
                   episode_minutes=task.episode_minutes, preserve_order=True,
                   utterances=utterances, corrections=corrections, burn_captions=task.burn_captions)
        if (path / "cancel").exists():
            raise InterruptedError("취소됨")
        return read(path / "export" / "edits.json")
    parent = path.parent / str(task.parent)
    if task.kind == "split":
        from app.services.broadcast_parts import generate
        windows = read(parent / "signals.json")["windows"]
        parts = generate(Path(video), path, windows, read(directory / "ready.json")["duration_ms"],
                         lambda p: split_progress(path, p))
        if (path / "cancel").exists():
            raise InterruptedError("취소됨")
        return {"parts": parts}
    if task.kind == "evaluate" and task.scope:
        from app.evaluation import evaluate_report
        publish(path / "labels.json", {"source":video, **task.scope.model_dump(),"highlights":intervals})
        return evaluate_report(parent / "report.json", path / "labels.json")
    import json
    target, start, end = review_input(parent, task)
    if not (task.consent and task.third_party_consent and 0 < task.estimate <= task.budget):
        raise ValueError("외부 전송 권한과 예산을 다시 확인하세요.")
    def check_review() -> None:
        if (path / "cancel").exists():
            raise InterruptedError("검수 취소됨")

    from app.services.review_context import context as review_context
    def prepare_context() -> str:
        evidence = review_context(parent,target,end-start,task.transcript,check_review)
        publish(path / "coverage.json",json.loads(evidence)["coverage"])
        check_review()
        return evidence
    if task.provider == "openai":
        from app.config import load_settings
        from app.llm.gpt_review import review
        key = load_settings().openai_api_key
        if not key:
            raise ValueError("OPENAI_API_KEY가 설정되지 않았습니다.")
        return review(target, start, end,
                      prepare_context(), task.provider_model,
                      key.get_secret_value(), task.budget, task.estimate, check_cancelled=check_review).model_dump()
    transcript = path / "review-context.txt"
    transcript.write_text(prepare_context(), encoding="utf-8")
    check_review()
    result = subprocess.run([sys.executable,"-m","app","review-clip",str(target),
        "--start-ms",str(start),"--end-ms",str(end),"--model",task.provider_model,
        "--allow-upload","--budget-won",str(task.budget),"--estimate-won",str(task.estimate),"--transcript",str(transcript)],
        capture_output=True, encoding="utf-8", errors="replace", env={**os.environ,"PYTHONIOENCODING":"utf-8"})
    if result.returncode:
        raise ValueError("외부 리뷰 실패: 서버 키, 모델, 예산 및 공급자 상태를 확인하세요.")
    return json.loads(result.stdout)


@media.catalog_action
def reconcile_interrupted() -> None:
    for state in media.ROOT.glob("*/jobs/*/state.json"):
        if read(state)["status"] != "running":
            continue
        try:
            with FileLock(str(state.parent / "worker.lock"), timeout=0):
                current = read(state)
                if current["status"] == "running":
                    publish(state, {**current, "status":"cancelled", "reason":"worker_stopped"})
        except Timeout:
            continue  # Another server's worker is alive and owns this job.


@media.catalog_action
def queued_jobs() -> list[tuple[Path, dict]]:
    states = sorted(media.ROOT.glob("*/jobs/*/state.json"), key=lambda p: p.stat().st_mtime)
    return [(state, read(state.parent / "task.json")) for state in states if read(state)["status"] == "queued"]


def poll(queue: str = "all") -> bool:
    import structlog
    for state, spec in queued_jobs():
        path = state.parent
        needs_gpu = spec["kind"] == "analysis" and spec["stt"] and spec["device"] != "cpu"
        if queue not in {"all", "gpu" if needs_gpu else "cpu"}:
            continue
        try:
            with FileLock(str(path / "worker.lock"), timeout=0):
                if read(state)["status"] != "queued":
                    continue
                publish(state, {"status":"running"})
                try:
                    if (path / "cancel").exists():
                        raise InterruptedError("취소됨")
                    result = execute(path, Task.model_validate(read(path / "task.json")))
                    publish(path / "result.json", result)
                    publish(state, {"status":"done"})
                except InterruptedError:
                    publish(state, {"status":"cancelled"})
                except Exception as exc:
                    structlog.get_logger().exception("web_job_failed", job=path.name)
                    publish(state, {**read(state), "status":"failed","error":str(exc)[:500]})
                return True
        except (Timeout, FileNotFoundError):
            continue
    return False


def worker() -> None:
    queue = os.environ.get("STUDIO_WORKER_QUEUE", "all")
    if queue not in {"cpu", "gpu", "all"}:
        raise ValueError("STUDIO_WORKER_QUEUE must be all, cpu or gpu")
    def serve(lane: str) -> None:
        while True:
            if not poll(lane):
                time.sleep(1)

    # An auxiliary CPU lane never claims CUDA/auto Whisper jobs. Existing
    # per-job file locks also cover competition with external worker processes.
    if queue == "all" and os.environ.get("STUDIO_PARALLEL_JOBS") == "2":
        from threading import Thread
        Thread(target=serve,args=("cpu",),daemon=True,name="studio-cpu-worker").start()
    serve(queue)


if __name__ == "__main__":
    from app.worker_lifecycle import join_server_job
    join_server_job()
    worker()
