import hashlib
from contextlib import closing

from fastapi.testclient import TestClient

from app import web_media
from app.access import connect, provision
from app.web import app


def test_signup_creates_isolated_org_atomically(tmp_path, monkeypatch):
    monkeypatch.setattr(web_media, "ROOT", tmp_path)
    registration = {"email":"editor@example.org","organization":"studio","password":"registration-test"}
    with TestClient(app) as client:
        url = "/api/session/signup"
        assert client.post(url,json=registration).status_code == 201
        assert client.post(url,json={**registration,"email":"other@example.org"}).status_code == 409
        assert client.post(url,json={**registration,"organization":"new"}).status_code == 409
        assert client.post(url,json={**registration,"email":"other@example.org","organization":"new"}).status_code == 201
        assert client.post(url,json={**registration,"claim_existing":True}).status_code == 422
        assert client.get("/api/media").status_code == 401
        assert client.post("/api/session/login",json={"username":registration["email"],
                                                     "password":registration["password"]}).is_success
        assert client.get("/api/media").json() == []


def test_org_session_and_draft(tmp_path, monkeypatch):
    monkeypatch.setattr(web_media,"ROOT",tmp_path)
    password = "test-password-123"
    with TestClient(app) as client:
        assert client.get("/api/media").status_code == 401
        for name,org,role in [("maker","a","editor"),("guest","a","viewer"),("other","b","admin")]:
            provision(name,org,role,password)
            assert client.post("/api/session/login",json={"username":name,"password":password}).is_success
            if name == "maker":
                mid = client.post("/api/media",json={"name":"clip.mp4","size":1}).json()["id"]
                url = f"/api/media/{mid}/draft"
                payload = {"revision":0,"rows":[]}
                assert client.put(url,json=payload).is_success
                assert client.put(url,json=payload).status_code == 409
            elif name == "guest":
                assert client.get(url).status_code == 403
                assert client.put(url,json=payload).status_code == 403
            else:
                assert client.get(url).status_code == 404
                assert client.get(f"/api/media/{mid}/jobs").status_code == 404
            assert client.post("/api/session/logout").is_success
            assert client.get(url).status_code == 401


def test_membership_switch_and_review(tmp_path, monkeypatch):
    monkeypatch.setattr(web_media,"ROOT",tmp_path)
    password = "test-password-123"
    with TestClient(app) as owner, TestClient(app) as reviewer:
        for client,name in [(owner,"producer"),(reviewer,"review")]:
            provision(name,name,"owner",password)
            assert client.post("/api/session/login",json={"username":name,"password":password}).is_success
        mid = owner.post("/api/media",json={"name":"clip.mp4","size":1}).json()["id"]
        url = f"/api/media/{mid}/draft"
        assert owner.put(url,json={"revision":0,"rows":[]}).is_success
        choice = {"organization":"producer"}
        assert reviewer.post("/api/session/organization",json=choice).status_code == 403
        assert owner.put("/api/session/members",json={"username":"review","role":"reviewer"}).is_success
        assert reviewer.post("/api/session/organization",json=choice).is_success
        assert reviewer.put(url,json={"revision":1,"rows":[]}).status_code == 403
        assert reviewer.post(url+"/approve",json={"revision":1}).is_success
        assert [x["action"] for x in owner.get(url+"/history").json()] == ["save","approve"]
        digest = hashlib.sha256(reviewer.cookies["studio_session"].encode()).hexdigest()
        with closing(connect()) as db:
            assert db.execute("SELECT 1 FROM active_org WHERE token=?",(digest,)).fetchone()
        assert reviewer.post("/api/session/logout").is_success
        with closing(connect()) as db:
            assert not db.execute("SELECT 1 FROM active_org WHERE token=?",(digest,)).fetchone()
