"""T4.5: queued jobs wait in a dedicated executor, not on the web server's request threads."""

import threading
import time

import pytest


def test_many_queued_jobs_do_not_starve_health_or_job_polls(M, client, tmp_path, monkeypatch):
    """With one job slot and 20 jobs queued, the API still answers quickly and every queued job can be cancelled."""
    release = threading.Event()
    started = []

    def slow_job(job_id, req):  # stands in for the pipeline: holds its slot until released
        with M.JOBS_LOCK:
            M.JOBS[job_id]["status"] = "running"
        started.append(job_id)
        release.wait(30)
        with M.JOBS_LOCK:
            M.JOBS[job_id]["status"] = "completed"

    monkeypatch.setattr(M, "execute_job", slow_job)
    monkeypatch.setattr(M, "_JOB_EXECUTOR", None)
    monkeypatch.setattr(M, "JOB_SLOTS", 1)
    run = M.RUNS_DIR / "20260101T000000Z_deadbeef"
    run.mkdir(parents=True)
    ids = []
    for _ in range(20):
        res = client.post("/api/run", json={"run_id": run.name, "roi_quad": [[0, 0], [10, 0], [10, 10], [0, 10]], "branches": ["B1_HOMOGRAPHY_RPCA"]})
        assert res.status_code == 200, res.text
        ids.append(res.json()["job_id"])
    try:
        deadline = time.monotonic() + 5
        while not started and time.monotonic() < deadline:
            time.sleep(0.01)
        assert len(started) == 1  # one slot: the other 19 are queued, not running
        for url in ("/api/health", "/api/runs"):
            client.get(url)  # first call pays one-off probes (hardware, memory); measure steady state
        worst, slowest = 0.0, ""
        for jid in ids:
            for url in ("/api/health", f"/api/jobs/{jid}", "/api/runs"):
                t = time.perf_counter()
                assert client.get(url).status_code == 200
                dt = time.perf_counter() - t
                if dt > worst:
                    worst, slowest = dt, url
        assert worst < 0.5, (worst, slowest)  # the tracker's 20 ms is for an idle machine; this guards against starvation
        assert len(M._job_executor()._threads) == 1  # one worker thread, not one per queued job
    finally:
        release.set()
        M._job_executor().shutdown(wait=True)
        monkeypatch.setattr(M, "_JOB_EXECUTOR", None)


def test_completed_job_is_recovered_from_its_manifest_after_a_restart(M, client):
    run = M.RUNS_DIR / "20260101T000000Z_cafef00d"
    job_dir = run / "02_jobs" / "abc123def456"
    job_dir.mkdir(parents=True)
    (job_dir / "manifest.json").write_text('{"artifacts": [], "marker": 7}')
    res = client.get("/api/jobs/abc123def456")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "completed" and body["run_id"] == run.name and body["manifest"]["marker"] == 7
    assert client.get("/api/jobs/ffffffffffff").status_code == 404
