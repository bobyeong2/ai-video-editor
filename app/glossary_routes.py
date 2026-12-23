"""Manage corrections for the active organization."""

from pathlib import Path, PureWindowsPath

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.access import authorize, identity
from app.services.glossary import (
    import_seed,
    load_corrections,
    load_seed_categories,
    remove_correction,
    save_correction,
)

router = APIRouter(prefix="/api/glossary")


class Correction(BaseModel):
    """A literal term and its replacement."""

    term: str = Field(pattern=r"\S")
    replacement: str = Field(pattern=r"\S")


def _path(*, write: bool = False) -> Path:
    _, org, role = identity.get()
    if write and role not in {"owner", "admin", "editor"}:
        raise HTTPException(403, "편집 권한이 필요합니다.")
    if any(char in '<>:"/\\|?*' or ord(char) < 32 for char in org):
        raise HTTPException(422, "조직명을 파일 이름으로 사용할 수 없습니다.")
    path = Path("storage/glossary") / f"{org}.json"
    if PureWindowsPath(path.name).is_reserved() or path.is_symlink():
        raise HTTPException(422, "사용할 수 없는 사전 경로입니다.")
    if path.exists() and path.resolve().name != path.name:
        raise HTTPException(409, "다른 조직의 사전 이름과 충돌합니다.")
    return path


@router.get("", dependencies=[Depends(authorize)])
def glossary() -> list[dict]:
    """List the active organization's corrections."""
    return load_corrections(_path())


@router.post("", dependencies=[Depends(authorize)])
def upsert(entry: Correction) -> Correction:
    """Create or update a correction."""
    save_correction(_path(write=True), entry.term, entry.replacement)
    return entry


@router.get("/seed", dependencies=[Depends(authorize)])
def seed_categories() -> dict[str, dict]:
    """List game categories available to import from the collected seed glossary."""
    return load_seed_categories()


@router.post("/seed/{game_key}", dependencies=[Depends(authorize)])
def import_seed_category(game_key: str) -> dict[str, int]:
    """Import a seed category's corrections into the active organization's glossary."""
    try:
        added = import_seed(_path(write=True), game_key)
    except KeyError as exc:
        raise HTTPException(404, exc.args[0]) from exc
    return {"added": added}


@router.delete("/{term:path}", dependencies=[Depends(authorize)])
def delete(term: str) -> dict[str, bool]:
    """Delete a correction by term."""
    if not remove_correction(_path(write=True), term):
        raise HTTPException(404, "등록되지 않은 용어입니다.")
    return {"deleted": True}
