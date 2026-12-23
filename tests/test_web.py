import pytest
from studio_test_client import signed_in_client as TestClient

from app import web
from app.environment import CheckResult


@pytest.mark.parametrize("available", [True, False])
def test_web_diagnostics(monkeypatch: pytest.MonkeyPatch, available: bool, tmp_path) -> None:
    from app import web_media
    monkeypatch.setattr(web_media, 'ROOT', tmp_path)
    check = CheckResult("ffmpeg", available, "fixture")
    monkeypatch.setattr(web, "run_diagnostics", lambda: [check])
    with TestClient(web.app) as client:
        assert "실행 환경 검사" in client.get("/").text
        response = client.get("/api/diagnostics")
        assert response.status_code == 200
        assert response.json() == {"healthy": available, "checks": [
            {"name": "ffmpeg", "available": available, "detail": "fixture"}]}
