import hashlib
import shutil
import subprocess
from pathlib import Path

import pytest
from studio_test_client import signed_in_client as TestClient

from app import web_jobs, web_media
from app.web import app


def exercise(video: Path, storage: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(web_media, "ROOT", storage)
    with TestClient(app) as client:
        item = client.post("/api/media", json={"name":video.name,"size":video.stat().st_size}).json()
        base = "/api/media/" + item["id"]
        with video.open("rb") as handle:
            for number, block in enumerate(iter(lambda: handle.read(item["part_size"]), b"")):
                assert client.put(f"{base}/parts/{number}", content=block,
                    headers={"X-SHA256":hashlib.sha256(block).hexdigest()}).is_success
        assert client.post(base + "/complete").is_success
        assert client.get(base + "/video", headers={"Range":"bytes=0-15"}).status_code == 206

        def run(task: dict) -> tuple[str, dict]:
            response = client.post(base + "/jobs", json=task)
            assert response.status_code == 202, response.text
            job = response.json()["id"]
            assert web_jobs.poll()
            status = next(j for j in client.get(base + "/jobs").json() if j["id"] == job)
            assert status["status"] == "done", status
            return job, client.get(f"{base}/jobs/{job}/files/result.json").json()

        analysis, report = run({"kind":"analysis","fraction":1})
        assert report["hours"]
        bounds = {"start_ms":0,"end_ms":1000}
        export, result = run({"kind":"export","intervals":[{**bounds,"name":"반전 장면"}]})
        assert result["edits"][0]["name"] == "반전 장면"
        assert result["edits"][0]["end_ms"] == 1000
        labels = {"name":"저챗 1","category":"토크"}
        assert client.put(f"{base}/jobs/{export}/episodes/final.mp4",json=labels).is_success
        listed = next(row for row in client.get(base+"/jobs").json() if row["id"]==export)
        assert listed["labels"]["final.mp4"] == labels
        assert client.put(base+"/jobs/folders",json={"key":"category:토크","name":"방송 토크"}).is_success
        listed = next(row for row in client.get(base+"/jobs").json() if row["id"]==export)
        assert listed["folder_names"]["category:토크"] == "방송 토크"
        item = next(row for row in client.get("/api/media").json() if row["id"] == base.split("/")[-1])
        assert item["upload_role"] == "admin" and item["uploaded_at"] > 0
        edl = client.get(f"{base}/jobs/{export}/files/timeline.edl")
        assert edl.is_success and "00:00:00:00 00:00:01:00" in edl.text
        for file in ("final.mp4","clip-0001.mp4","edits.csv"):
            assert client.get(f"{base}/jobs/{export}/files/{file}").is_success
        preview = f"{base}/jobs/{export}/files/final.mp4"
        response = client.get(preview, headers={"Range":"bytes=0-15"})
        assert response.status_code == 206
        assert response.headers["content-disposition"].startswith("inline;")
        assert client.get(preview+"?download=true").headers["content-disposition"].startswith("attachment;")
        evaluation, metrics = run({"kind":"evaluate","parent":analysis,"scope":bounds,"intervals":[bounds]})
        assert metrics["labels"] == 1
        assert client.delete(f"{base}/jobs/{evaluation}").is_success
        assert client.get(f"{base}/jobs/{evaluation}/files/result.json").status_code == 404
        assert client.get(preview).is_success
        assert client.get(base + "/video").is_success


def test_web_workflow(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    if not shutil.which("ffmpeg"):
        pytest.skip("FFmpeg required")
    video = tmp_path / "sample.mp4"
    subprocess.run(["ffmpeg","-v","error","-f","lavfi","-i","testsrc2=s=160x90:r=30",
                    "-t","2","-c:v","libx264",str(video)], check=True)
    exercise(video, tmp_path / "store", monkeypatch)
