"""Tests for 2026-12-26 functionality audit remediations: /api/health and /api/runs metadata."""

import json
from fastapi.testclient import TestClient


def test_health_includes_concurrency_and_quota(M):
    client = TestClient(M.app, base_url="http://127.0.0.1")
    r = client.get("/api/health")
    assert r.status_code == 200
    data = r.json()
    assert "max_concurrent_jobs" in data
    assert "max_runs_gb" in data
    assert data["max_concurrent_jobs"] == M.JOB_SLOTS


def test_list_runs_includes_manifest_case_and_mode(M, tmp_path, monkeypatch):
    runs = tmp_path / "runs"
    r1 = runs / "20261226_010101_aaaaaaaa"
    r2 = runs / "20261226_010102_bbbbbbbb"
    (r1 / "00_source").mkdir(parents=True)
    (r2 / "00_source").mkdir(parents=True)
    (r1 / "manifest.json").write_text(
        json.dumps({"mode": "preview", "case": {"case_id": "CASE-42", "examiner": "J. Doe"}}),
        encoding="utf-8",
    )
    (r2 / "manifest.json").write_text("{not-json", encoding="utf-8")
    monkeypatch.setattr(M, "RUNS_DIR", runs)

    client = TestClient(M.app, base_url="http://127.0.0.1")
    resp = client.get("/api/runs")
    assert resp.status_code == 200
    by_id = {x["run_id"]: x for x in resp.json()["runs"]}

    assert by_id["20261226_010101_aaaaaaaa"]["mode"] == "preview"
    assert by_id["20261226_010101_aaaaaaaa"]["case_id"] == "CASE-42"
    assert by_id["20261226_010101_aaaaaaaa"]["examiner"] == "J. Doe"

    assert by_id["20261226_010102_bbbbbbbb"]["mode"] is None
    assert by_id["20261226_010102_bbbbbbbb"]["case_id"] is None
    assert by_id["20261226_010102_bbbbbbbb"]["examiner"] is None
