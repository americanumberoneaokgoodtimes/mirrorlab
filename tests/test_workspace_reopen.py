"""T5.1 server side: a stored run can be reopened with only its run id, and its manifest and bundle are reachable."""
import io
import zipfile

from conftest import run_job, write_video


def test_reopen_with_only_run_id_and_fetch_manifest_and_bundle(M, client, tmp_path):
    video = write_video(M, tmp_path / "clip.avi", n=8, fps=15)
    manifest = run_job(client, video, ["B9_LENS_GLINT"])
    rid = manifest["run_id"]

    listing = client.get("/api/runs").json()
    row = next(r for r in listing["runs"] if r["run_id"] == rid)
    assert row["source_file"] == "clip.avi" and row["has_manifest"] is True
    assert "total_size_mb" in listing and "max_runs_gb" in listing

    res = client.post("/api/reimport_range", json={"run_id": rid})
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["run_id"] == rid and data["analysis"]["preview_frames"]
    assert data["media"]["sha256"] == manifest["source_sha256"]

    m = client.get(f"/api/runs/{rid}/manifest.json")
    assert m.status_code == 200 and m.json()["job_id"] == manifest["job_id"]

    plain = zipfile.ZipFile(io.BytesIO(client.get(f"/api/runs/{rid}/bundle.zip").content)).namelist()
    withsrc = zipfile.ZipFile(io.BytesIO(client.get(f"/api/runs/{rid}/bundle.zip?include_source=1").content)).namelist()
    assert not any(n.startswith("00_source/") for n in plain)
    assert any(n.startswith("00_source/") for n in withsrc)
