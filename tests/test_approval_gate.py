"""Editor-role exports must match a reviewer-approved composition (draft); owner/admin bypass.

See app/web_jobs.py's enqueue() and app/web_media.py's approved_composition()/draft endpoints.
"""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import web_media
from app.access import provision
from app.web import app
from app.web_media import publish

PASSWORD = "test-password-123"
JOB_ID = "44444444-4444-4444-4444-444444444444"
ROWS = [{"name": "하이라이트", "start_ms": 0, "end_ms": 1000}]


def _login(client: TestClient, name: str, role: str) -> None:
    provision(name, "studio", role, PASSWORD)
    assert client.post("/api/session/login", json={"username": name, "password": PASSWORD}).is_success


def _register_video(client: TestClient, root: Path) -> str:
    media_id = client.post("/api/media", json={"name": "source.mp4", "size": 10}).json()["id"]
    directory = root / media_id
    publish(directory / "ready.json", {"duration_ms": 60000, "audio": []})
    (directory / "source.mp4").write_bytes(b"stub")
    return media_id


def _analysis_job(root: Path, media_id: str, job_id: str) -> None:
    path = root / media_id / "jobs" / job_id
    path.mkdir(parents=True)
    publish(path / "task.json", {"kind": "analysis", "index": None})
    publish(path / "state.json", {"status": "done"})


def _export(client: TestClient, media_id: str, parent: str | None = None) -> int:
    body = {"kind": "export", "intervals": ROWS, **({"parent": parent} if parent else {})}
    return client.post(f"/api/media/{media_id}/jobs", json=body).status_code


@pytest.fixture
def two_users(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(web_media, "ROOT", tmp_path)
    with TestClient(app) as editor, TestClient(app) as reviewer:
        _login(editor, "crew", "editor")
        _login(reviewer, "lead", "reviewer")
        media_id = _register_video(editor, tmp_path)
        _analysis_job(tmp_path, media_id, JOB_ID)
        yield editor, reviewer, media_id


def test_editor_export_blocked_without_any_draft(two_users) -> None:
    editor, _, media_id = two_users
    assert _export(editor, media_id, JOB_ID) == 403


def test_editor_export_blocked_with_unapproved_draft(two_users) -> None:
    editor, _, media_id = two_users
    assert editor.put(f"/api/media/{media_id}/draft",
                       json={"revision": 0, "rows": ROWS, "parent": JOB_ID}).is_success
    assert _export(editor, media_id, JOB_ID) == 403


def test_editor_export_allowed_once_approved(two_users) -> None:
    editor, reviewer, media_id = two_users
    editor.put(f"/api/media/{media_id}/draft", json={"revision": 0, "rows": ROWS, "parent": JOB_ID})
    assert reviewer.post(f"/api/media/{media_id}/draft/approve", json={"revision": 1}).is_success
    assert _export(editor, media_id, JOB_ID) == 202


def test_editor_export_blocked_when_intervals_changed_after_approval(two_users) -> None:
    editor, reviewer, media_id = two_users
    editor.put(f"/api/media/{media_id}/draft", json={"revision": 0, "rows": ROWS, "parent": JOB_ID})
    reviewer.post(f"/api/media/{media_id}/draft/approve", json={"revision": 1})
    body = {"kind": "export", "parent": JOB_ID,
            "intervals": [{"name": "다른 구간", "start_ms": 2000, "end_ms": 3000}]}
    assert editor.post(f"/api/media/{media_id}/jobs", json=body).status_code == 403


def test_editor_export_blocked_for_different_parent(two_users) -> None:
    editor, reviewer, media_id = two_users
    editor.put(f"/api/media/{media_id}/draft", json={"revision": 0, "rows": ROWS, "parent": JOB_ID})
    reviewer.post(f"/api/media/{media_id}/draft/approve", json={"revision": 1})
    assert _export(editor, media_id, None) == 403


def test_editor_resave_after_approval_invalidates_it(two_users) -> None:
    editor, reviewer, media_id = two_users
    editor.put(f"/api/media/{media_id}/draft", json={"revision": 0, "rows": ROWS, "parent": JOB_ID})
    reviewer.post(f"/api/media/{media_id}/draft/approve", json={"revision": 1})
    assert editor.put(f"/api/media/{media_id}/draft",
                       json={"revision": 2, "rows": ROWS, "parent": JOB_ID}).is_success
    assert _export(editor, media_id, JOB_ID) == 403


def test_owner_bypasses_approval_entirely(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(web_media, "ROOT", tmp_path)
    with TestClient(app) as owner:
        _login(owner, "producer", "owner")
        media_id = _register_video(owner, tmp_path)
        _analysis_job(tmp_path, media_id, JOB_ID)
        assert _export(owner, media_id, JOB_ID) == 202
