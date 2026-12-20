"""Audit items G-08 (failed analyses leave a record), G-13 (export records), G-15 (stream facts)."""

import hashlib
import io
import json
import zipfile

import pytest

from conftest import run_job, write_video


@pytest.fixture
def clip(M, tmp_path):
    return write_video(M, tmp_path / "clip.mp4", 12, 15.0)


def test_a_failed_analysis_logs_what_it_removed(M, client, tmp_path):
    junk = b"this is not a video" * 50
    res = client.post("/api/analyze", files={"file": ("broken.mp4", junk, "video/mp4")})
    assert res.status_code == 422
    sha = hashlib.sha256(junk).hexdigest()
    assert sha in res.json()["detail"]
    line = (M.RUNS_DIR / "deletions.log").read_text().strip().splitlines()[-1]
    assert f"analyze_failed sha256={sha}" in line and line.endswith(str(len(junk)))


def test_the_manifest_records_how_the_stream_is_encoded(client, clip):
    stream = run_job(client, clip, ["B1_HOMOGRAPHY_RPCA"])["source_decode"]["stream"]
    assert "unavailable" in stream or stream["codec_name"]


def test_window_export_leaves_a_record_that_the_bundle_carries(M, client, clip):
    manifest = run_job(client, clip, ["B1_HOMOGRAPHY_RPCA"])
    run_id = manifest["run_id"]
    res = client.post("/api/export_window_video", json={"run_id": run_id, "roi_quad": manifest["roi_quad"]})
    assert res.status_code == 200, res.text
    out = res.json()
    record = json.loads((M.RUNS_DIR / run_id / out["rel_path"]).with_suffix(".json").read_text())
    assert record["output_sha256"] == out["sha256"] and record["source_sha256"] == manifest["source_sha256"]

    bundle = client.get(f"/api/runs/{run_id}/bundle.zip")
    assert bundle.status_code == 200, bundle.text
    zf = zipfile.ZipFile(io.BytesIO(bundle.content))
    sums = zf.read("CHECKSUMS.sha256").decode()
    assert f"{out['sha256']}  {out['rel_path']}" in sums
    assert out["rel_path"].replace(".mp4", ".json") in zf.namelist()

    (M.RUNS_DIR / run_id / out["rel_path"]).write_bytes(b"tampered")
    assert client.get(f"/api/runs/{run_id}/bundle.zip").status_code == 409
