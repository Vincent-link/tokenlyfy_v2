"""认证 API：注册与登录"""

import os
import tempfile

import pytest

fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from hello_agents.api.app import create_app
from hello_agents.api.auth_store import AuthStore


@pytest.fixture
def auth_client(monkeypatch):
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    monkeypatch.setenv("AUTH_DB_PATH", path)
    monkeypatch.setenv("JWT_SECRET", "test-secret")
    monkeypatch.setenv("AUTH_ENABLED", "1")
    app = create_app()
    client = TestClient(app)
    yield client
    try:
        os.unlink(path)
    except OSError:
        pass


def test_register_login_and_me(auth_client):
    email = "user@example.com"
    password = "password123"
    reg = auth_client.post("/auth/register", json={"email": email, "password": password})
    assert reg.status_code == 201
    reg_body = reg.json()
    assert reg_body["ok"] is True
    assert reg_body["user"]["email"] == email
    token = reg_body["access_token"]

    login = auth_client.post("/auth/login", json={"email": email, "password": password})
    assert login.status_code == 200
    assert login.json()["access_token"]

    me = auth_client.get("/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200
    assert me.json()["user"]["email"] == email

    dup = auth_client.post("/auth/register", json={"email": email, "password": password})
    assert dup.status_code == 409


def test_google_dev_mock(monkeypatch, auth_client):
    monkeypatch.setenv("AUTH_DEV_MOCK_GOOGLE", "1")
    res = auth_client.post(
        "/auth/google",
        json={"id_token": "mock:google.user@example.com"},
    )
    assert res.status_code == 200
    assert res.json()["user"]["email"] == "google.user@example.com"
