"""Check execute()'s caption validation and post-render cancellation check."""

import json
from pathlib import Path
from uuid import UUID

import pytest

from app.web_jobs import Task, execute


MEDIA_ID = "11111111-1111-1111-1111-111111111111"
PARENT_ID = "22222222-2222-2222-2222-222222222222"


def _media(tmp_path: Path) -> Path:
    directory = tmp_path / MEDIA_ID
    directory.mkdir()
    (directory / "meta.json").write_text(json.dumps({"name": "source.mp4"}), encoding="utf-8")
    (directory / "source.mp4").write_bytes(b"stub")
    return directory


def _job(media_dir: Path, job_id: str) -> Path:
    path = media_dir / "jobs" / job_id
    path.mkdir(parents=True)
    (path / "task.json").write_text(json.dumps({"org_id": None}), encoding="utf-8")
    return path


def _parent_analysis(media_dir: Path, job_id: str) -> Path:
    """A parent job with the signals.json every real completed analysis has,
    plus the media-level ready.json the activity-cuts lookup reads."""
    parent = _job(media_dir, job_id)
    (parent / "signals.json").write_text(json.dumps({"windows": []}), encoding="utf-8")
    if not (media_dir / "ready.json").exists():
        (media_dir / "ready.json").write_text(json.dumps({"duration_ms": 10000}), encoding="utf-8")
    return parent


def test_captions_without_parent_are_skipped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    media_dir = _media(tmp_path)
    job = _job(media_dir, "job1")
    seen = {}
    def stub(report, output, **kwargs):
        seen.update(kwargs)
        output.mkdir(parents=True)
        (output / "edits.json").write_text(json.dumps({"edits": []}), encoding="utf-8")
    monkeypatch.setattr("app.services.export.export", stub)
    task = Task(kind="export", intervals=[{"start_ms": 0, "end_ms": 1000}])
    execute(job, task)
    assert seen["utterances"] is None


def test_captions_without_transcript_are_skipped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    media_dir = _media(tmp_path)
    _parent_analysis(media_dir, PARENT_ID)  # analysis job exists, but never ran STT (no transcripts.json)
    job = _job(media_dir, "job1")
    seen = {}
    def stub(report, output, **kwargs):
        seen.update(kwargs)
        output.mkdir(parents=True)
        (output / "edits.json").write_text(json.dumps({"edits": []}), encoding="utf-8")
    monkeypatch.setattr("app.services.export.export", stub)
    task = Task(kind="export", intervals=[{"start_ms": 0, "end_ms": 1000}], parent=UUID(PARENT_ID))
    execute(job, task)
    assert seen["utterances"] is None


def test_captions_with_transcript_are_always_included(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Captions are a default deliverable now: no opt-in flag needed when a transcript exists."""
    media_dir = _media(tmp_path)
    parent = _parent_analysis(media_dir, PARENT_ID)
    utterances = [{"start_ms": 0, "end_ms": 500, "track": "1", "text": "안녕"}]
    (parent / "transcripts.json").write_text(json.dumps({"utterances": utterances}), encoding="utf-8")
    job = _job(media_dir, "job1")
    seen = {}
    def stub(report, output, **kwargs):
        seen.update(kwargs)
        output.mkdir(parents=True)
        (output / "edits.json").write_text(json.dumps({"edits": []}), encoding="utf-8")
    monkeypatch.setattr("app.services.export.export", stub)
    task = Task(kind="export", intervals=[{"start_ms": 0, "end_ms": 1000}], parent=UUID(PARENT_ID))
    execute(job, task)
    assert seen["utterances"] == utterances


def test_manual_intervals_with_parent_compute_activity_cuts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    media_dir = _media(tmp_path)
    _parent_analysis(media_dir, PARENT_ID)
    job = _job(media_dir, "job1")
    monkeypatch.setattr("app.services.broadcast_parts.transitions", lambda windows, duration: [1234])
    monkeypatch.setattr("app.services.chapters.activity_boundaries",
                         lambda rows, windows, edges, duration: [5678])
    def stub(report, output, **kwargs):
        output.mkdir(parents=True)
        (output / "edits.json").write_text(json.dumps({"edits": []}), encoding="utf-8")
    monkeypatch.setattr("app.services.export.export", stub)
    task = Task(kind="export", intervals=[{"start_ms": 0, "end_ms": 1000}], parent=UUID(PARENT_ID))
    execute(job, task)
    assert json.loads((job / "report.json").read_text(encoding="utf-8"))["activity_cuts"] == [5678]


def test_manual_intervals_without_parent_keep_empty_activity_cuts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    media_dir = _media(tmp_path)
    job = _job(media_dir, "job1")
    def stub(report, output, **kwargs):
        output.mkdir(parents=True)
        (output / "edits.json").write_text(json.dumps({"edits": []}), encoding="utf-8")
    monkeypatch.setattr("app.services.export.export", stub)
    task = Task(kind="export", intervals=[{"start_ms": 0, "end_ms": 1000}])
    execute(job, task)
    assert json.loads((job / "report.json").read_text(encoding="utf-8"))["activity_cuts"] == []


def test_cancel_after_render_raises_interrupted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    media_dir = _media(tmp_path)
    job = _job(media_dir, "job1")
    def stub(report, output, **kwargs):
        output.mkdir(parents=True)
        (output / "edits.json").write_text(json.dumps({"edits": []}), encoding="utf-8")
        (job / "cancel").touch()  # cancellation requested while rendering was in progress
    monkeypatch.setattr("app.services.export.export", stub)
    task = Task(kind="export", intervals=[{"start_ms": 0, "end_ms": 1000}])
    with pytest.raises(InterruptedError):
        execute(job, task)
