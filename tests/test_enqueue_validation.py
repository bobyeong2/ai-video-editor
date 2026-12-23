"""Check job-creation validation gaps: manual export parent checks, partial-analysis guards."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from studio_test_client import signed_in_client

from app import web_media
from app.web import app
from app.web_media import publish

JOB_ID = "33333333-3333-3333-3333-333333333333"
UNKNOWN_ID = "11111111-1111-1111-1111-111111111111"


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(web_media, "ROOT", tmp_path)
    with signed_in_client(app) as session:
        yield session


def _register_video(client: TestClient) -> str:
    media_id = client.post("/api/media", json={"name": "source.mp4", "size": 10}).json()["id"]
    directory = Path(media_id)
    publish(directory / "ready.json", {"duration_ms": 60000, "audio": []})
    (directory / "source.mp4").write_bytes(b"stub")
    return media_id


def _analysis_job(media_id: str, job_id: str, *, status: str = "done",
                   kind: str = "analysis", index: int | None = None) -> None:
    path = Path(media_id) / "jobs" / job_id
    path.mkdir(parents=True)
    publish(path / "task.json", {"kind": kind, "index": index})
    publish(path / "state.json", {"status": status})
    publish(path / "signals.json", {"windows": []})
    if kind == "analysis":
        publish(path / "result.json", {"ranked": [], "hours": []})


def test_manual_export_rejects_unknown_parent(client: TestClient) -> None:
    media_id = _register_video(client)
    body = {"kind": "export", "intervals": [{"start_ms": 0, "end_ms": 1000}], "parent": UNKNOWN_ID}
    response = client.post(f"/api/media/{media_id}/jobs", json=body)
    assert response.status_code == 404


def test_manual_export_rejects_unfinished_parent(client: TestClient) -> None:
    media_id = _register_video(client)
    _analysis_job(media_id, JOB_ID, status="running")
    body = {"kind": "export", "intervals": [{"start_ms": 0, "end_ms": 1000}], "parent": JOB_ID}
    response = client.post(f"/api/media/{media_id}/jobs", json=body)
    assert response.status_code == 409


def test_manual_export_rejects_non_analysis_parent(client: TestClient) -> None:
    media_id = _register_video(client)
    _analysis_job(media_id, JOB_ID, kind="export")
    body = {"kind": "export", "intervals": [{"start_ms": 0, "end_ms": 1000}], "parent": JOB_ID}
    response = client.post(f"/api/media/{media_id}/jobs", json=body)
    assert response.status_code == 422


def test_manual_export_accepts_done_analysis_parent(client: TestClient) -> None:
    media_id = _register_video(client)
    _analysis_job(media_id, JOB_ID)
    body = {"kind": "export", "intervals": [{"start_ms": 0, "end_ms": 1000}], "parent": JOB_ID}
    response = client.post(f"/api/media/{media_id}/jobs", json=body)
    assert response.status_code == 202


def test_length_recommendation_rejects_partial_analysis(client: TestClient) -> None:
    media_id = _register_video(client)
    _analysis_job(media_id, JOB_ID, index=0)
    response = client.get(f"/api/media/{media_id}/jobs/{JOB_ID}/length-recommendation")
    assert response.status_code == 409
