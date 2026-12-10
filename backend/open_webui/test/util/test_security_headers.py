import pytest
from fastapi import FastAPI, Response
from fastapi.testclient import TestClient

from open_webui.utils.security_headers import SecurityHeadersMiddleware


@pytest.fixture
def client(monkeypatch):
    monkeypatch.delenv("CACHE_CONTROL", raising=False)
    app = FastAPI()
    app.add_middleware(SecurityHeadersMiddleware)

    @app.get("/api/v1/files/{id}/content/{file_name}")
    @app.get("/oauth/{provider}/callback")
    @app.get("/static/{file_name}")
    def plain():
        return Response(b"x")

    @app.get("/api/v1/own")
    def own():
        return Response(b"x", headers={"Cache-Control": "private, no-cache"})

    sub = FastAPI()

    @sub.get("/socket.io/")
    def polling():
        return Response(b"x")

    app.mount("/ws", sub)
    return TestClient(app)


@pytest.mark.parametrize(
    "path",
    ["/api/v1/files/1/content/a.png", "/oauth/google/callback", "/ws/socket.io/"],
)
def test_private_by_default(client, path):
    assert client.get(path).headers["cache-control"] == "private"


def test_route_header_is_kept(client):
    assert client.get("/api/v1/own").headers["cache-control"] == "private, no-cache"


def test_static_is_left_alone(client):
    assert "cache-control" not in client.get("/static/a.png").headers


def test_env_setting_wins(client, monkeypatch):
    monkeypatch.setenv("CACHE_CONTROL", "no-store")
    assert client.get("/api/v1/own").headers["cache-control"] == "no-store"
