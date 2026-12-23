import hashlib
import tracemalloc
from concurrent.futures import ThreadPoolExecutor

from studio_test_client import signed_in_client as TestClient

from app import web_media
from app.web import app


def test_large_session_negotiation_preserves_older_uploads(tmp_path, monkeypatch):
    monkeypatch.setattr(web_media, "ROOT", tmp_path)
    with TestClient(app) as client:
        response = client.post("/api/media", json={"name":"large.mp4","size":1024**3})
        item = response.json()
        assert item["part_size"] == 16 * 1024**2
        base = "/api/media/" + item["id"]
        assert client.get(base).json()["part_size"] == item["part_size"]
        # v1 persisted only name and size, including for large inputs.
        web_media.publish(tmp_path / item["id"] / "meta.json", {"name":"large.mp4","size":1024**3})
        assert client.get(base).json()["part_size"] == 4 * 1024**2


def test_resumed_upload(tmp_path, monkeypatch):
    monkeypatch.setattr(web_media, "ROOT", tmp_path)
    monkeypatch.setattr(web_media, "PART", 4)
    def register(path, fingerprint):
        assert fingerprint == hashlib.sha256(b"abcdef").hexdigest()
        return {"duration_ms":1000, "audio":[]}
    monkeypatch.setattr(web_media, "register", register)
    with TestClient(app) as client:
        media = client.post("/api/media", json={"name": "vod.mp4", "size": 6}).json()["id"]
        base = f"/api/media/{media}"
        assert client.get(base + "/progress").json()["stage"] == "waiting"
        merging = tmp_path / media / "merging"
        merging.write_bytes(b"ab")
        assert client.get(base + "/progress").json() == {"stage":"merging", "bytes":2, "total":6}
        merging.unlink()
        def put(index, data):
            return client.put(f"{base}/parts/{index}", content=data,
                              headers={"x-sha256": hashlib.sha256(data).hexdigest()})
        assert put(1, b"ef").is_success
        assert client.post(base + "/complete").status_code == 409
    with TestClient(app) as client:
        assert list(client.get(base).json()["parts"]) == ["1"]
        assert put(1, b"ef").is_success
        assert put(1, b"xx").status_code == 409
        assert put(0, b"abcd").is_success
        assert client.post(base + "/complete").is_success
        assert client.post(base + "/complete").is_success
        assert client.get(base + "/video").content == b"abcdef"
        assert client.get(base + "/progress").json()["stage"] == "ready"


def test_merge_memory_is_bounded_and_concurrent_completion_is_idempotent(tmp_path, monkeypatch):
    monkeypatch.setattr(web_media, "ROOT", tmp_path)
    monkeypatch.setattr(web_media, "register", lambda path, fingerprint: {"duration_ms":1000, "audio":[]})
    block = b"x" * web_media.PART
    digest = hashlib.sha256(block).hexdigest()
    with TestClient(app) as client:
        size = 8 * len(block)
        media = client.post("/api/media", json={"name":"large.mkv","size":size}).json()["id"]
        base = f"/api/media/{media}"
        for i in range(8):
            assert client.put(f"{base}/parts/{i}",content=block,headers={"X-SHA256":digest}).is_success
        tracemalloc.start()
        try:
            with ThreadPoolExecutor(2) as pool:
                results = list(pool.map(lambda _: client.post(base + "/complete"), range(2)))
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        assert all(r.is_success for r in results)
        assert peak < size // 2
        assert (tmp_path / media / "source.mkv").stat().st_size == size
