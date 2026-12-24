"""VOD cache lifecycle: POST /api/media/vod-cache/clear, and DELETE /api/media/{id}
cleaning up the chzzk cache file a deleted video no longer needs.

See app/web_media.py's clear_vod_cache() and delete_media(). Registered media keeps
its own hard-linked copy of source.mp4, so clearing the raw download cache never
touches imported media, and deleting a video doesn't touch its source.mp4 twin.
"""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import web_media
from app.access import provision
from app.web import app
from app.web_media import publish

PASSWORD = "test-password-123"


def _login(client: TestClient, name: str, role: str) -> None:
    provision(name, "studio", role, PASSWORD)
    assert client.post("/api/session/login", json={"username": name, "password": PASSWORD}).is_success


def _import_chzzk_video(client: TestClient, root: Path, cache_file: str) -> str:
    """Register a video the way import_chzzk() would, without the real download."""
    media_id = client.post("/api/media", json={"name": f"{cache_file}.mp4", "size": 10}).json()["id"]
    directory = root / media_id
    meta = json.loads((directory / "meta.json").read_text(encoding="utf-8"))
    publish(directory / "meta.json", {**meta, "source": "chzzk", "chzzk_cache_file": cache_file})
    publish(directory / "ready.json", {"duration_ms": 1000, "audio": []})
    return media_id


@pytest.fixture
def cache_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(web_media, "ROOT", tmp_path)
    cache = tmp_path / "vod-cache"
    cache.mkdir()
    return cache


def test_owner_clears_completed_downloads_only(cache_dir: Path) -> None:
    completed = cache_dir / "chzzk-16759292.mp4"
    completed.write_bytes(b"x" * 100)
    partial = cache_dir / "chzzk-16759292.partial.mp4"
    partial.write_bytes(b"y" * 10)
    lock = cache_dir / "chzzk-16759292.mp4.lock"
    lock.write_bytes(b"")
    unrelated = cache_dir / "notes.txt"
    unrelated.write_bytes(b"keep me")

    with TestClient(app) as client:
        _login(client, "owner1", "owner")
        response = client.post("/api/media/vod-cache/clear")
        assert response.status_code == 200
        assert response.json() == {"removed": 1, "freed_bytes": 100}

    assert not completed.exists()
    assert partial.exists()
    assert lock.exists()
    assert unrelated.exists()


def test_editor_cannot_clear_cache(cache_dir: Path) -> None:
    completed = cache_dir / "chzzk-1.mp4"
    completed.write_bytes(b"x")
    with TestClient(app) as client:
        _login(client, "editor1", "editor")
        assert client.post("/api/media/vod-cache/clear").status_code == 403
    assert completed.exists()


def test_clear_without_cache_dir_is_a_noop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(web_media, "ROOT", tmp_path)
    with TestClient(app) as client:
        _login(client, "owner2", "owner")
        response = client.post("/api/media/vod-cache/clear")
        assert response.status_code == 200
        assert response.json() == {"removed": 0, "freed_bytes": 0}


def test_deleting_last_video_using_a_cache_file_removes_it(cache_dir: Path) -> None:
    cached = cache_dir / "chzzk-16759292.mp4"
    cached.write_bytes(b"x")
    with TestClient(app) as client:
        _login(client, "owner3", "owner")
        media_id = _import_chzzk_video(client, cache_dir.parent, "chzzk-16759292.mp4")
        assert client.delete(f"/api/media/{media_id}").is_success
    assert not cached.exists()


def test_deleting_video_keeps_cache_while_another_video_still_uses_it(cache_dir: Path) -> None:
    cached = cache_dir / "chzzk-16759292.mp4"
    cached.write_bytes(b"x")
    with TestClient(app) as client:
        _login(client, "owner4", "owner")
        first = _import_chzzk_video(client, cache_dir.parent, "chzzk-16759292.mp4")
        second = _import_chzzk_video(client, cache_dir.parent, "chzzk-16759292.mp4")
        assert client.delete(f"/api/media/{first}").is_success
        assert cached.exists()
        assert client.delete(f"/api/media/{second}").is_success
    assert not cached.exists()


def test_deleting_local_upload_does_not_touch_cache(cache_dir: Path) -> None:
    other = cache_dir / "chzzk-1.mp4"
    other.write_bytes(b"x")
    with TestClient(app) as client:
        _login(client, "owner5", "owner")
        media_id = client.post("/api/media", json={"name": "clip.mp4", "size": 10}).json()["id"]
        publish(cache_dir.parent / media_id / "ready.json", {"duration_ms": 1000, "audio": []})
        assert client.delete(f"/api/media/{media_id}").is_success
    assert other.exists()
