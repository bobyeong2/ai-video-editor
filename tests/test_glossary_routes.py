"""Exercise glossary access with real studio sessions."""

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import web_media
from app.access import provision
from app.services import glossary as glossary_service
from app.web import app

URL = "/api/glossary"
ENTRY = {"term": "bot", "replacement": "바텀"}
SEED = {"games": {"demo": {"label": "데모", "terms": ["a"],
                           "corrections": [{"term": "노 플", "replacement": "노플"}]}}}


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(web_media, "ROOT", tmp_path)
    seed_path = tmp_path / "seed.json"
    seed_path.write_text(json.dumps(SEED), encoding="utf-8")
    monkeypatch.setattr(glossary_service, "_SEED_PATH", seed_path)
    with TestClient(app) as session:
        yield session


def login(client: TestClient, role: str, org: str = "studio") -> None:
    password = "fixture-password"
    provision(role, org, role, password)
    credentials = {"username": role, "password": password}
    assert client.post("/api/session/login", json=credentials).is_success


def test_requires_login(client: TestClient) -> None:
    assert client.get(URL).status_code == 401
    assert client.post(URL, json=ENTRY).status_code == 401
    assert client.delete(f"{URL}/bot").status_code == 401


def test_reviewer_read_only(client: TestClient) -> None:
    login(client, "reviewer")
    assert client.get(URL).json() == []
    assert client.post(URL, json=ENTRY).status_code == 403
    assert client.delete(f"{URL}/bot").status_code == 403


def test_viewer_has_no_glossary_access(client: TestClient) -> None:
    # View-only: viewers may stream finished videos but not browse org metadata.
    login(client, "viewer")
    assert client.get(URL).status_code == 403
    assert client.post(URL, json=ENTRY).status_code == 403
    assert client.delete(f"{URL}/bot").status_code == 403


@pytest.mark.parametrize("role", ["owner", "admin", "editor"])
def test_edit(client: TestClient, role: str) -> None:
    login(client, role)
    assert client.post(URL, json=ENTRY).is_success
    assert Path("storage/glossary/studio.json").is_file()
    assert client.get(URL).json() == [ENTRY]
    assert client.delete(f"{URL}/bot").is_success
    assert client.get(URL).json() == []
    assert client.delete(f"{URL}/bot").status_code == 404


def test_validation(client: TestClient) -> None:
    login(client, "owner")
    for field in ENTRY:
        for blank in ("", "   "):
            assert client.post(URL, json={**ENTRY, field: blank}).status_code == 422


def test_seed_requires_login(client: TestClient) -> None:
    assert client.get(f"{URL}/seed").status_code == 401
    assert client.post(f"{URL}/seed/demo").status_code == 401


def test_reviewer_seed_read_only(client: TestClient) -> None:
    login(client, "reviewer")
    assert client.get(f"{URL}/seed").json() == {"demo": {"label": "데모", "terms": 1, "corrections": 1}}
    assert client.post(f"{URL}/seed/demo").status_code == 403


def test_viewer_has_no_seed_access(client: TestClient) -> None:
    login(client, "viewer")
    assert client.get(f"{URL}/seed").status_code == 403
    assert client.post(f"{URL}/seed/demo").status_code == 403


@pytest.mark.parametrize("role", ["owner", "admin", "editor"])
def test_seed_import(client: TestClient, role: str) -> None:
    login(client, role)
    assert client.post(f"{URL}/seed/demo").json() == {"added": 1}
    assert client.get(URL).json() == [{"term": "노 플", "replacement": "노플"}]
    assert client.post(f"{URL}/seed/demo").json() == {"added": 0}


def test_seed_unknown_category(client: TestClient) -> None:
    login(client, "owner")
    assert client.post(f"{URL}/seed/missing").status_code == 404


def test_separate_organizations(client: TestClient) -> None:
    login(client, "owner")
    assert client.post(URL, json=ENTRY).is_success
    login(client, "editor", "other")
    assert client.get(URL).json() == []
    login(client, "admin", "../studio")
    assert client.post(URL, json=ENTRY).status_code == 422
