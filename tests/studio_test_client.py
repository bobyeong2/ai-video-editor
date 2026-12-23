from contextlib import contextmanager
import sqlite3

from fastapi.testclient import TestClient

from app.access import provision


@contextmanager
def signed_in_client(app, role="admin"):
    password = "test-fixture-password"
    try:
        provision("test-editor","studio",role,password)
    except sqlite3.IntegrityError:
        pass
    with TestClient(app) as client:
        assert client.post("/api/session/login", json={"username":"test-editor","password":password}).is_success
        yield client
