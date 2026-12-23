"""Apply and persist game terminology corrections."""

import json
import re
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import RLock

import structlog

_lock = RLock()
_log = structlog.get_logger()
_SEED_PATH = Path("app/data/game_glossary_seed.json")


def apply_corrections(text: str, corrections: list[dict]) -> str:
    """Reserve longer matches first, always using the original text."""
    occupied = bytearray(len(text))
    edits: list[tuple[int, int, str]] = []
    for entry in sorted(corrections, key=lambda item: len(item["term"]), reverse=True):
        term = entry["term"]
        if not term:
            continue
        for match in re.finditer(re.escape(term), text, re.IGNORECASE):
            start, end = match.span()
            if any(occupied[start:end]):
                continue
            occupied[start:end] = b"\x01" * (end - start)
            edits.append((start, end, entry["replacement"]))

    parts = []
    cursor = 0
    for start, end, replacement in sorted(edits):
        parts.append(text[cursor:start])
        parts.append(replacement)
        cursor = end
    parts.append(text[cursor:])
    return "".join(parts)


def load_corrections(path: Path) -> list[dict]:
    """Read the glossary or start with an empty list."""
    with _lock:
        try:
            return json.loads(path.read_text(encoding="utf-8"))["corrections"]
        except FileNotFoundError:
            return []


def _write(path: Path, entries: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, delete_on_close=False
    ) as stream:
        json.dump({"corrections": entries}, stream, ensure_ascii=False, indent=2)
        stream.close()
        Path(stream.name).replace(path)
    _log.info("glossary_saved", count=len(entries))


def save_correction(path: Path, term: str, replacement: str) -> None:
    """Update a term in place or append a new entry."""
    if not term.strip() or not replacement.strip():
        raise ValueError("Term and replacement must contain text")
    with _lock:
        entries = load_corrections(path)
        for entry in entries:
            if entry["term"].casefold() == term.casefold():
                entry["replacement"] = replacement
                break
        else:
            entries.append({"term": term, "replacement": replacement})
        _write(path, entries)


def _seed_games() -> dict:
    try:
        return json.loads(_SEED_PATH.read_text(encoding="utf-8"))["games"]
    except FileNotFoundError:
        return {}


def load_seed_categories() -> dict[str, dict]:
    """List importable seed glossary categories with their term/correction counts."""
    return {
        key: {"label": game["label"], "terms": len(game["terms"]), "corrections": len(game["corrections"])}
        for key, game in _seed_games().items()
    }


def import_seed(path: Path, game_key: str) -> int:
    """Add a seed category's corrections not already present; return the count added."""
    games = _seed_games()
    if game_key not in games:
        raise KeyError(f"알 수 없는 게임 카테고리: {game_key}")
    with _lock:
        entries = load_corrections(path)
        existing = {entry["term"].casefold() for entry in entries}
        added = 0
        for correction in games[game_key]["corrections"]:
            if correction["term"].casefold() in existing:
                continue
            entries.append({"term": correction["term"], "replacement": correction["replacement"]})
            existing.add(correction["term"].casefold())
            added += 1
        if added:
            _write(path, entries)
    return added


def remove_correction(path: Path, term: str) -> bool:
    """Remove a matching term if present."""
    with _lock:
        entries = load_corrections(path)
        for index, entry in enumerate(entries):
            if entry["term"].casefold() == term.casefold():
                entries.pop(index)
                _write(path, entries)
                return True
        return False
