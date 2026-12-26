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


REBIND = {"Host": "attacker.example:8000", "Origin": "http://attacker.example:8000"}


def test_dns_rebinding_with_matching_origin_is_stopped_by_host_guard(client):
    assert client.delete("/api/runs/20240101T000000Z_deadbeef", headers=REBIND).status_code == 400
    res = client.post("/api/analyze", files={"file": ("a.avi", b"x", "application/octet-stream")}, headers=REBIND)
    assert res.status_code == 400
    assert client.get("/api/runs", headers=REBIND).status_code == 400


def test_foreign_origin_head_artifact_and_health_post(client):
    h = {"Origin": "https://evil.example"}
    assert client.head("/api/runs", headers=h).status_code == 403
    assert client.get("/api/runs/20240101T000000Z_deadbeef/00_source/a.avi", headers=h).status_code == 403
    assert client.post("/api/health", headers=h).status_code == 403


def test_host_header_forms(client):
    assert client.get("/api/health", headers={"Host": "localhost."}).status_code == 400
    assert client.get("/api/health", headers={"Host": "[::1]:8000"}).status_code == 200


def test_origin_guard_checks_scheme_and_host(client):
    assert client.get("/api/runs", headers={"Origin": "https://localhost:8000", "Host": "localhost:8000"}).status_code == 403
    assert client.get("/api/runs", headers={"Origin": "http://localhost:8000", "Host": "localhost:8000"}).status_code == 200


def test_chunked_oversize_upload_returns_413_not_500(M, client, monkeypatch):
    """T1.1: a body over the limit with no honest Content-Length must give 413 JSON, not a 500."""
    monkeypatch.setattr(M, "MAX_UPLOAD_BYTES", 1000)
    monkeypatch.setattr(M, "UPLOAD_FORM_OVERHEAD_BYTES", 0)

    boundary = "mlboundary"

    def chunks():
        yield (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="a.avi"\r\n'
               "Content-Type: video/x-msvideo\r\n\r\n").encode()
        for _ in range(5):
            yield b"x" * 600
        yield f"\r\n--{boundary}--\r\n".encode()

    r = client.post("/api/analyze", content=chunks(), headers={"content-type": f"multipart/form-data; boundary={boundary}"})
    assert r.status_code == 413
    assert "exceeds" in r.json()["detail"]
