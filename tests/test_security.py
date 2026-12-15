"""Cross-origin and Host-header protection of the Python backend (audit Task 4)."""

import pytest

EVIL = ["null", "https://evil.example"]


@pytest.fixture(autouse=True)
def default_security(M):
    M.configure_security(M._initial_cors_origins(), allow_file_origin=False, restrict_host=True)
    yield
    M.configure_security(M._initial_cors_origins(), allow_file_origin=False, restrict_host=True)


@pytest.mark.parametrize("origin", EVIL)
def test_foreign_origin_cannot_read_or_change(client, origin):
    h = {"Origin": origin}
    res = client.get("/api/runs", headers=h)
    assert "access-control-allow-origin" not in res.headers
    assert res.status_code == 403
    assert client.delete("/api/runs/20240101T000000Z_deadbeef", headers=h).status_code == 403
    res = client.post("/api/analyze", files={"file": ("a.avi", b"x", "application/octet-stream")}, headers=h)
    assert res.status_code == 403
    pre = client.options(
        "/api/runs/x", headers={**h, "Access-Control-Request-Method": "DELETE"}
    )
    assert pre.headers.get("access-control-allow-origin") is None


def test_default_origins_exclude_null(M):
    assert "null" not in M._initial_cors_origins()


def test_allow_file_origin_flag(M, client):
    M.configure_security(M._initial_cors_origins(), allow_file_origin=True, restrict_host=True)
    res = client.get("/api/runs", headers={"Origin": "null"})
    assert res.status_code == 200
    assert res.headers["access-control-allow-origin"] == "null"


def test_foreign_host_rejected_on_loopback(client):
    assert client.get("/api/health", headers={"Host": "attacker.example"}).status_code == 400
    assert client.get("/api/health", headers={"Host": "localhost:8000"}).status_code == 200


def test_same_origin_and_originless_work(client):
    assert client.get("/api/runs").status_code == 200
    same = client.get("/api/runs", headers={"Origin": "http://127.0.0.1:8000"})
    assert same.status_code == 200
    # Not in the CORS list, but equals its own Host header.
    h = {"Origin": "http://localhost:9999", "Host": "localhost:9999"}
    assert client.get("/api/runs", headers=h).status_code == 200


def test_401_carries_cors_headers_for_allowed_origin(M, client, monkeypatch):
    monkeypatch.setattr(M, "API_TOKEN", "secret")
    res = client.get("/api/runs", headers={"Origin": "http://localhost:8000"})
    assert res.status_code == 401
    assert res.headers["access-control-allow-origin"] == "http://localhost:8000"
    ok = client.get("/api/runs", headers={"X-MirrorLab-Token": "secret"})
    assert ok.status_code == 200
