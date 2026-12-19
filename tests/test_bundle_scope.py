"""T1.8: the default bundle covers the latest job only; a broken older job blocks only scope=all."""

import io
import time
import zipfile

from conftest import run_job, write_video


def _second_job(client, manifest):
    body = {"run_id": manifest["run_id"], "roi_quad": manifest["roi_quad"], "branches": ["B9_LENS_GLINT"]}
    res = client.post("/api/run", json=body)
    assert res.status_code == 200, res.text
    job_id = res.json()["job_id"]
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        job = client.get(f"/api/jobs/{job_id}").json()
        if job["status"] not in ("queued", "running"):
            break
        time.sleep(0.05)
    assert job["status"] == "completed", job
    return job["manifest"]


def test_older_broken_job_does_not_block_latest_bundle(M, client, tmp_path):
    first = run_job(client, write_video(M, tmp_path / "clip.avi", n=6, fps=15), ["B9_LENS_GLINT"])
    run_dir = tmp_path / "runs" / first["run_id"]
    second = _second_job(client, first)
    assert second["job_id"] != first["job_id"]

    art = first["artifacts"][0]
    (run_dir / art["rel_path"]).write_bytes(b"corrupt")

    res = client.get(f"/api/runs/{first['run_id']}/bundle.zip")
    assert res.status_code == 200, res.text
    names = zipfile.ZipFile(io.BytesIO(res.content)).namelist()
    assert f"02_jobs/{second['job_id']}/manifest.json" in names
    assert f"02_jobs/{first['job_id']}/manifest.json" not in names

    res = client.get(f"/api/runs/{first['run_id']}/bundle.zip", params={"scope": "all"})
    assert res.status_code == 409
    assert any(p["path"] == art["rel_path"] for p in res.json()["detail"]["problems"])

    assert client.get(f"/api/runs/{first['run_id']}/bundle.zip", params={"scope": "bogus"}).status_code == 422
