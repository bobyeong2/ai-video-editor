"""Resumable uploads backed by immutable numbered parts on local disk."""
import hashlib
import json
import os
import re
import shutil
import sqlite3
import time
from contextlib import closing
from functools import wraps
from pathlib import Path
from uuid import UUID, uuid4

from anyio import open_file
from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import FileResponse
from filelock import FileLock, Timeout
from pydantic import BaseModel, Field

from app.media.segments import run
from app.media.probe import parse_ffprobe_json
from app.services.ingest import ingest_media
from app.vod.downloader import download_vod
from app.vod.resolver import resolve_vod

router = APIRouter(prefix="/api/media")
ROOT = Path("storage/web-media")
PART = 4 * 1024 * 1024
LARGE_PART = 16 * 1024 * 1024


def catalog_action(action):
    """Serialize short catalog mutations against job creation and retry."""
    @wraps(action)
    def locked(*args, **kwargs):
        ROOT.mkdir(parents=True, exist_ok=True)
        with FileLock(str(ROOT / "actions.lock")):
            return action(*args, **kwargs)
    return locked


def remove_managed(path: Path, trash: Path) -> None:
    root = ROOT.resolve()
    for target in (path, trash):
        if not target.resolve().is_relative_to(root) or target.resolve() == root:
            raise HTTPException(409, "관리 저장소 밖의 경로입니다.")
    try:
        trash.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            path.rename(trash)
        if trash.exists():
            shutil.rmtree(trash)
    except OSError as exc:
        raise HTTPException(409, "파일 사용이 끝난 후 삭제를 다시 시도하세요.") from exc


def check_idle(path: Path) -> None:
    try:
        with FileLock(str(path / "worker.lock"), timeout=0):
            pass
    except Timeout as exc:
        raise HTTPException(409, "워커가 작업을 마친 후 삭제하세요.") from exc


class Upload(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    size: int = Field(gt=0, le=256 * 1024**3)


def read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def publish(path: Path, data: dict) -> None:
    temp = path.with_name(uuid4().hex + ".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    try:
        for attempt in range(6):
            try:
                temp.replace(path)
                return
            except PermissionError as exc:
                # Windows readers can briefly deny replacement of an open state file.
                if getattr(exc, "winerror", None) not in {5, 32} or attempt == 5:
                    raise
                time.sleep(.01 * (attempt + 1))
    finally:
        temp.unlink(missing_ok=True)


def folder(media_id: UUID) -> Path:
    directory = ROOT / str(media_id)
    if not (directory / "meta.json").is_file():
        raise HTTPException(404, "등록되지 않은 영상입니다.")
    return directory


def source(directory: Path) -> Path:
    path = directory / ("source" + Path(read(directory / "meta.json")["name"]).suffix.lower())
    if not path.is_file():
        raise HTTPException(409, "영상 등록이 완료되지 않았습니다.")
    return path


@router.post("", status_code=201)
def create(data: Upload) -> dict:
    if Path(data.name).suffix.lower() not in {".mp4", ".mkv"}:
        raise HTTPException(422, "MP4 또는 MKV를 선택하세요.")
    media_id = uuid4()
    directory = ROOT / str(media_id)
    directory.mkdir(parents=True)
    from app.access import assign, identity
    assign(media_id)
    part_size = LARGE_PART if data.size >= 1024**3 else PART
    actor, _, role = identity.get()
    publish(directory / "meta.json", {**data.model_dump(), "part_size": part_size,
            "uploaded_by":actor,"upload_role":role,"uploaded_at":int(time.time())})
    return {"id": str(media_id), "part_size": part_size}


@router.get("")
@catalog_action
def library() -> list[dict]:
    from app.access import owned
    ids = owned()
    return [{"id": p.parent.name, "uploaded_at":int(p.parent.stat().st_ctime),
             "duration_ms":read(p.parent/"ready.json").get("duration_ms"), **read(p)} for p in ROOT.glob("*/meta.json")
            if p.parent.name in ids and (p.parent / "ready.json").is_file()]


@router.delete("/{media_id}")
@catalog_action
def delete_media(media_id: UUID) -> dict:
    directory = ROOT / str(media_id)
    trash = ROOT / ".deleted" / str(media_id)
    cached_name = None
    if not trash.exists():
        folder(media_id)
        if not (directory / "ready.json").is_file():
            raise HTTPException(409, "등록이 끝난 영상만 삭제할 수 있습니다.")
        for state in directory.glob("jobs/*/state.json"):
            if read(state)["status"] in {"queued", "running"}:
                raise HTTPException(409, "대기·실행 작업을 먼저 취소하세요.")
            check_idle(state.parent)
        cached_name = read(directory / "meta.json").get("chzzk_cache_file")
    remove_managed(directory, trash)
    # Chzzk imports hard-link the cache into source.mp4, so the cache survives this
    # delete on its own; clean it up too unless another registered video still uses it
    # (the cache is shared across orgs, since it's keyed by the public VOD number).
    if cached_name and not any(
        read(p).get("chzzk_cache_file") == cached_name for p in ROOT.glob("*/meta.json")
    ):
        (ROOT / "vod-cache" / cached_name).unlink(missing_ok=True)
    database = ROOT / "catalog.sqlite3"
    if database.is_file():
        with closing(sqlite3.connect(database)) as db, db:
            db.execute("PRAGMA foreign_keys=ON")
            for suffix in (".mp4", ".mkv"):
                old = str((directory / ("source" + suffix)).resolve())
                row = db.execute("SELECT id FROM recordings WHERE path=?", (old,)).fetchone()
                if row is None:
                    continue
                replacement = next((p.parent for p in ROOT.glob("*/ready.json")
                                    if read(p).get("recording_id") == row[0]), None)
                if replacement is None:
                    db.execute("DELETE FROM recordings WHERE id=?", row)
                else:
                    db.execute("UPDATE recordings SET path=? WHERE id=?",
                               (str(source(replacement).resolve()), row[0]))
    return {"deleted": str(media_id)}


@router.get("/{media_id}")
def status(media_id: UUID) -> dict:
    directory = folder(media_id)
    return {"part_size": PART, **read(directory / "meta.json"),
            "parts": {p.name.split(".")[0]: p.name.split(".")[1]
                      for p in directory.glob("*.*.part")},
            "ready": (directory / "ready.json").is_file(),
            "metadata": read(directory / "ready.json") if (directory / "ready.json").is_file() else None}


@router.put("/{media_id}/parts/{number}")
async def part(media_id: UUID, number: int, request: Request,
               x_sha256: str = Header(pattern="^[0-9a-f]{64}$")) -> dict:
    directory = folder(media_id)
    meta = read(directory / "meta.json")
    part_size = meta.get("part_size", PART)
    remaining = meta["size"] - number * part_size
    if number < 0 or remaining <= 0 or (directory / "ready.json").exists():
        raise HTTPException(409, "업로드할 수 없는 파트입니다.")
    expected = min(part_size, remaining)
    temp = directory / (uuid4().hex + ".incoming")
    digest = hashlib.sha256()
    count = 0
    try:
        async with await open_file(temp, "xb") as output:
            async for block in request.stream():
                count += len(block)
                if count > expected:
                    raise HTTPException(413, "파트 크기 초과")
                digest.update(block)
                await output.write(block)
        if count != expected or digest.hexdigest() != x_sha256:
            raise HTTPException(422, "파트 길이 또는 체크섬 불일치")
        # Publish a single immutable digest per index, even across API processes.
        with FileLock(str(directory / f"{number}.lock")):
            prior = next(directory.glob(f"{number}.*.part"), None)
            target = directory / f"{number}.{x_sha256}.part"
            if prior and prior != target:
                raise HTTPException(409, "다른 내용의 파트가 이미 존재합니다.")
            if not prior and not (directory / "ready.json").exists():
                temp.replace(target)
        return {"number": number}
    finally:
        temp.unlink(missing_ok=True)


@router.get("/{media_id}/progress")
def progress(media_id: UUID) -> dict:
    directory = folder(media_id)
    meta = read(directory / "meta.json")
    if (directory / "ready.json").exists():
        return {"stage": "ready"}
    try:
        merged = (directory / "merging").stat().st_size
    except FileNotFoundError:
        destination = directory / ("source" + Path(meta["name"]).suffix.lower())
        return {"stage": "validating" if destination.exists() else "waiting"}
    return {"stage": "merging", "bytes": merged, "total": meta["size"]}


def register(path: Path, fingerprint: str | None = None) -> dict:
    payload = run(["ffprobe", "-v", "error", "-format_whitelist", "mov,matroska,webm",
                           "-protocol_whitelist", "file", "-show_format", "-show_streams",
                           "-of", "json", str(path)])
    info = parse_ffprobe_json(path, payload)
    if not any(s.codec_type == "video" for s in info.streams):
        raise ValueError("영상 트랙이 없습니다.")
    registered = ingest_media(path, ROOT / "catalog.sqlite3", probe_function=lambda _: info,
                              verified_fingerprint=fingerprint)
    return {"duration_ms": info.duration_ms, "recording_id": registered.recording.id,
            "audio": [s.stream_index for s in info.streams if s.codec_type == "audio"]}


@router.post("/{media_id}/complete")
def complete(media_id: UUID) -> dict:
    directory = folder(media_id)
    with FileLock(str(directory / "complete.lock")):
        ready = directory / "ready.json"
        if ready.exists():
            return read(ready)
        meta = read(directory / "meta.json")
        temp = directory / "merging"
        try:
            parts = {int(p.name.split(".", 1)[0]): p for p in directory.glob("*.*.part")}
            part_size = meta.get("part_size", PART)
            digest = hashlib.sha256()
            with temp.open("wb") as out:
                for index in range((meta["size"] + part_size - 1) // part_size):
                    path = parts.get(index)
                    if path is None:
                        raise HTTPException(409, f"누락 파트: {index}")
                    with path.open("rb") as handle:
                        while block := handle.read(1024 * 1024):
                            out.write(block)
                            digest.update(block)
            destination = directory / ("source" + Path(meta["name"]).suffix.lower())
            temp.replace(destination)
            result = register(destination, digest.hexdigest())
            publish(ready, result)
            for path in directory.glob("*.*.part"):
                path.unlink()
            return result
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(422, "영상 정보를 읽을 수 없습니다.") from exc
        finally:
            temp.unlink(missing_ok=True)


@router.post("/chzzk/import")
def import_chzzk(url: str) -> dict:
    try:
        vod = resolve_vod(url)
        path = download_vod(vod, ROOT / "vod-cache")
        # Keep the real stream title as the display name (and the .mp4 suffix, since
        # source() derives the stored file's extension from it) instead of the cache
        # filename; track the cache file separately so deletion can find it again.
        title = (vod.title or f"치지직 VOD {vod.video_number}")[:240]
        item = create(Upload(name=f"{title}.mp4", size=path.stat().st_size))
        directory = folder(UUID(item["id"]))
        publish(directory / "meta.json", {**read(directory / "meta.json"),
                "source": "chzzk", "chzzk_cache_file": path.name})
        os.link(path, directory / "source.mp4")
        info = register(directory / "source.mp4")
        publish(directory / "ready.json", info)
        return item
    except (RuntimeError, ValueError, OSError) as exc:
        raise HTTPException(422, "치지직 VOD를 등록하지 못했습니다.") from exc


VOD_CACHE_FILE = re.compile(r"chzzk-[0-9]+\.mp4")


@router.post("/vod-cache/clear")
def clear_vod_cache() -> dict:
    """Remove completed raw VOD downloads. Registered media keeps its own hard-linked
    copy, so this never touches anything already imported. In-progress downloads are
    left alone (they're still named *.partial.mp4 until the transfer finishes)."""
    from app.access import identity
    if identity.get()[2] not in {"owner", "admin"}:
        raise HTTPException(403, "관리자만 VOD 캐시를 비울 수 있습니다.")
    cache = ROOT / "vod-cache"
    removed, freed = 0, 0
    if cache.is_dir():
        for path in cache.iterdir():
            if path.is_file() and VOD_CACHE_FILE.fullmatch(path.name):
                freed += path.stat().st_size
                path.unlink()
                removed += 1
    return {"removed": removed, "freed_bytes": freed}


@router.get("/{media_id}/video")
def video(media_id: UUID) -> FileResponse:
    directory = folder(media_id)
    if not (directory / "ready.json").exists():
        raise HTTPException(409, "영상 검증이 완료되지 않았습니다.")
    return FileResponse(source(directory))


@router.get("/{media_id}/thumbnail")
def thumbnail(media_id: UUID) -> FileResponse:
    directory = folder(media_id)
    ready = directory / "ready.json"
    if not ready.is_file():
        raise HTTPException(409, "영상 검증이 완료되지 않았습니다.")
    image = directory / "thumbnail.jpg"
    with FileLock(str(directory / "thumbnail.lock")):
        if not image.is_file():
            seek = min(30, (read(ready).get("duration_ms") or 0) / 10000)
            pending = directory / "thumbnail.pending.jpg"
            try:
                run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-ss", str(seek),
                     "-i", str(source(directory)), "-map", "0:v:0", "-frames:v", "1",
                     "-vf", "scale=320:-2", "-update", "1", str(pending)])
                pending.replace(image)
            except (OSError, ValueError) as exc:
                raise HTTPException(404, "대표 장면을 만들 수 없습니다.") from exc
            finally:
                pending.unlink(missing_ok=True)
    return FileResponse(image, media_type="image/jpeg", headers={"Cache-Control":"private, no-cache"})


class CutDraft(BaseModel):
    name: str = Field(default="", max_length=120)
    start_ms: int = Field(ge=0)
    end_ms: int = Field(gt=0)


class Draft(BaseModel):
    revision: int = Field(ge=0)
    rows: list[CutDraft] = Field(max_length=5000)
    parent: UUID | None = None


@router.get("/{media_id}/draft")
def draft(media_id: UUID) -> dict:
    directory = folder(media_id)
    latest = max((directory / "draft-history").glob("*.json"), default=None)
    file = latest or directory / "draft.json"
    return read(file) if file.exists() else {"revision":0,"rows":[]}


@router.put("/{media_id}/draft")
@catalog_action
def save_draft(media_id: UUID, data: Draft) -> dict:
    from app.access import identity
    previous = draft(media_id)
    if previous["revision"] != data.revision:
        raise HTTPException(409, "팀원이 먼저 저장했습니다. 새로고침 후 변경 사항을 확인하세요.")
    result = {**data.model_dump(mode="json"), "revision":data.revision+1,"editor":identity.get()[0],
              "org_id":identity.get()[1], "at":int(time.time()), "action":"save"}
    append_revision(media_id, previous, result)
    return result


def append_revision(media_id: UUID, previous: dict, result: dict) -> None:
    history = folder(media_id) / "draft-history"
    history.mkdir(exist_ok=True)
    old = history / f"{previous['revision']:012}.json"
    if previous["revision"] and not old.exists():
        publish(old, previous)
    publish(history / f"{result['revision']:012}.json",result)


class Approval(BaseModel):
    revision: int = Field(ge=1)


@router.post("/{media_id}/draft/approve")
@catalog_action
def approve(media_id: UUID, data: Approval) -> dict:
    from app.access import identity
    actor, org, role = identity.get()
    if role not in {"owner","admin","reviewer"}:
        raise HTTPException(403, "검토 권한이 필요합니다.")
    previous = draft(media_id)
    if previous["revision"] != data.revision or previous.get("action") == "approve":
        raise HTTPException(409, "최신 미승인 버전을 선택하세요.")
    result = {**previous,"revision":data.revision+1,"editor":actor,"org_id":org,
              "action":"approve","at":int(time.time())}
    append_revision(media_id,previous,result)
    return result


@router.get("/{media_id}/draft/history")
def draft_history(media_id: UUID) -> list[dict]:
    return [read(file) for file in sorted((folder(media_id)/"draft-history").glob("*.json"))]


def approved_composition(media_id: UUID, parent: UUID | None) -> list[dict] | None:
    """Rows of the latest draft, but only if it is still an approved match for this
    parent analysis — any later save (or a different parent) invalidates it."""
    current = draft(media_id)
    if current.get("action") != "approve" or current.get("parent") != (str(parent) if parent else None):
        return None
    return current["rows"]


class Assignment(BaseModel):
    assigned_to: str | None = Field(default=None, max_length=200)


@router.put("/{media_id}/assignment")
@catalog_action
def assign_editor(media_id: UUID, data: Assignment) -> dict:
    from app.access import connect, identity
    _, org, role = identity.get()
    if role not in {"owner","admin"}:
        raise HTTPException(403, "조직 소유자만 담당자를 지정할 수 있습니다.")
    if data.assigned_to is not None:
        with closing(connect()) as db:
            if not db.execute("SELECT 1 FROM memberships WHERE member=? AND org=?",
                              (data.assigned_to,org)).fetchone():
                raise HTTPException(422,"현재 조직의 멤버를 지정하세요.")
    file = folder(media_id) / "meta.json"
    publish(file,{**read(file),"assigned_to":data.assigned_to,"org_id":org})
    return data.model_dump()
