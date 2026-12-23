from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from studio_test_client import signed_in_client as TestClient

from app import web_jobs, web_media
from app.web import app
from app.web_media import publish, read


def test_worker_failure_resumes_only_missing_segment(tmp_path, monkeypatch):
    from app.media import segments
    from app import signals
    monkeypatch.setattr(web_media, "ROOT", tmp_path)
    calls = []
    attempts = []
    both_active = Barrier(2, timeout=10)
    monkeypatch.setenv("STUDIO_SEGMENT_WORKERS", "2")

    def prepare(video, chunk, index, audio):
        calls.append(index)
        both_active.wait()
        chunk.mkdir()
        publish(chunk / "manifest.json", {"source":str(video), "duration_ms":400000})

    def extract(manifest, output):
        attempts.append(manifest.parent.name)
        if manifest.parent.name == "segment-1" and attempts.count("segment-1") == 1:
            raise ValueError("failed segment")
        publish(output, {"windows":[]})

    monkeypatch.setattr(segments, "prepare_segments", prepare)
    monkeypatch.setattr(signals, "extract", extract)
    with TestClient(app) as client:
        media = client.post("/api/media", json={"name":"x.mp4","size":4}).json()["id"]
        path = tmp_path / media
        (path / "source.mp4").touch()
        publish(path / "ready.json", {"audio":[], "duration_ms":400000})
        base = f"/api/media/{media}/jobs"
        job = client.post(base, json={"kind":"analysis"}).json()["id"]
        with ThreadPoolExecutor(max_workers=2) as pool:
            assert sorted(pool.map(lambda _: web_jobs.poll(), range(2))) == [False, True]
        assert client.get(base).json()[0]["status"] == "failed"
        assert client.post(f"{base}/{job}/retry").is_success
        assert web_jobs.poll()
        assert sorted(calls) == [0,1]
        assert sorted(attempts) == ["segment-0","segment-1","segment-1"]
        assert read(path / "jobs" / job / "state.json")["status"] == "done"


def test_delete_cancelled_analysis_then_media(tmp_path, monkeypatch):
    monkeypatch.setattr(web_media, "ROOT", tmp_path)
    with TestClient(app) as client:
        media = client.post("/api/media", json={"name":"x.mp4","size":4}).json()["id"]
        directory = tmp_path / media
        source = directory / "source.mp4"
        source.write_bytes(b"test")
        publish(directory / "ready.json", {"audio":[], "duration_ms":1000})
        base = f"/api/media/{media}"
        job = client.post(base + "/jobs", json={"kind":"analysis"}).json()["id"]
        url = f"{base}/jobs/{job}"
        assert client.delete(base).status_code == 409
        assert client.delete(url).status_code == 409
        assert client.post(url + "/cancel").is_success
        assert client.delete(url).is_success
        assert client.get(base + "/jobs").json() == []
        assert source.read_bytes() == b"test"
        assert client.delete(base).is_success
        assert not directory.exists()
        assert client.get("/api/media").json() == []
