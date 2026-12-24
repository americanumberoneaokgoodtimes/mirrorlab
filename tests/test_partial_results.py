"""A finished branch is visible through the job API while later branches are still running."""
import threading
import time

from conftest import write_video


def test_b1_results_are_listed_while_b2_is_still_running(M, client, tmp_path, monkeypatch):
    video = write_video(M, tmp_path / "clip.avi", 12, 10)
    gate, reached = threading.Event(), threading.Event()
    real_b2 = M.run_b2_optical_flow

    def held_b2(*a, **kw):  # stands in for a long B2: blocks until the test has looked
        reached.set()
        assert gate.wait(60)
        return real_b2(*a, **kw)

    monkeypatch.setattr(M, "run_b2_optical_flow", held_b2)
    with video.open("rb") as fh:
        analyzed = client.post("/api/analyze", files={"file": (video.name, fh, "application/octet-stream")}).json()
    res = client.post("/api/run", json={"run_id": analyzed["run_id"], "roi_quad": analyzed["analysis"]["roi_quad"],
                                         "branches": ["B1_HOMOGRAPHY_RPCA", "B2_OPTICAL_FLOW"]})
    assert res.status_code == 200, res.text
    job_id = res.json()["job_id"]
    try:
        assert reached.wait(90), "B2 never started"
        job = client.get(f"/api/jobs/{job_id}").json()
        assert job["status"] == "running"
        assert job["manifest"] is None
        part = job["partial_artifacts"]
        assert part, "B1 finished but nothing is listed"
        assert {a["branch"] for a in part} <= {"B1_HOMOGRAPHY_RPCA", "SOURCE"}
        assert any(a["branch"] == "B1_HOMOGRAPHY_RPCA" for a in part)
        for a in part:
            assert a["provisional"] is True
            assert "sha256" not in a and "video_sha256" not in a
            assert a["url"].startswith(f"/api/runs/{analyzed['run_id']}/")
            assert client.get(a["url"]).status_code == 200, a["url"]  # the file can already be fetched
    finally:
        gate.set()
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        job = client.get(f"/api/jobs/{job_id}").json()
        if job["status"] not in ("queued", "running"):
            break
        time.sleep(0.05)
    assert job["status"] == "completed", job["error"]
    assert job["partial_artifacts"] == []  # the manifest carries the sealed list
    final = {a["id"]: a for a in job["manifest"]["artifacts"]}
    for a in part:
        assert a["id"] in final and final[a["id"]]["sha256"]  # every early entry is in the sealed record, now hashed
    assert any(a["branch"] == "B2_OPTICAL_FLOW" for a in final.values())
