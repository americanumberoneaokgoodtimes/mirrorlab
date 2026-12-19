import hashlib
import io
import json
import time
import zipfile

from conftest import run_job, write_video


def _sha(b):
    return hashlib.sha256(b).hexdigest()


def _make_run(M, client, tmp_path):
    video = write_video(M, tmp_path / "clip.avi", n=6, fps=15)
    manifest = run_job(client, video, ["B9_LENS_GLINT"])
    return manifest, tmp_path / "runs" / manifest["run_id"]


def _bundle(client, run_id, **params):
    return client.get(f"/api/runs/{run_id}/bundle.zip", params=params)


def test_intact_bundle_matches_manifest_paths_and_hashes(M, client, tmp_path):
    manifest, run_dir = _make_run(M, client, tmp_path)
    res = _bundle(client, manifest["run_id"])
    assert res.status_code == 200, res.text
    zf = zipfile.ZipFile(io.BytesIO(res.content))
    names = set(zf.namelist())
    assert {"manifest.json", "manifest.sha256", "CHECKSUMS.sha256", "source_integrity.json"} <= names
    assert f"02_jobs/{manifest['job_id']}/manifest.json" in names
    assert not any(n.startswith("00_source/") for n in names)
    assert manifest["bundle_layout"]
    for art in manifest["artifacts"]:
        assert art["rel_path"] in names  # archive path == rel_path
        assert _sha(zf.read(art["rel_path"])) == art["sha256"]
        if art.get("video_rel_path"):
            assert art["video_rel_path"] in names
            assert _sha(zf.read(art["video_rel_path"])) == art["video_sha256"]
    sums = dict(line.split("  ", 1)[::-1] for line in zf.read("CHECKSUMS.sha256").decode().splitlines())
    for name in names - {"CHECKSUMS.sha256", "manifest.sha256", "verify_bundle.py"}:
        assert sums[name] == _sha(zf.read(name))
    assert zf.read("manifest.sha256").decode().split()[0] == _sha(zf.read("manifest.json"))
    src = json.loads(zf.read("source_integrity.json"))
    assert src["sha256"] == manifest["source_sha256"]


def test_include_source_adds_the_source(M, client, tmp_path):
    manifest, run_dir = _make_run(M, client, tmp_path)
    zf = zipfile.ZipFile(io.BytesIO(_bundle(client, manifest["run_id"], include_source=1).content))
    name = f"00_source/{manifest['source_file']}"
    assert _sha(zf.read(name)) == manifest["source_sha256"]


def test_tampered_artifact_is_409_and_named(M, client, tmp_path):
    manifest, run_dir = _make_run(M, client, tmp_path)
    art = manifest["artifacts"][0]
    (run_dir / art["rel_path"]).write_bytes(b"tampered")
    res = _bundle(client, manifest["run_id"])
    assert res.status_code == 409
    problems = res.json()["detail"]["problems"]
    assert [(p["path"], p["status"]) for p in problems] == [(art["rel_path"], "mismatch")]
    assert problems[0]["expected"] == art["sha256"][:12]
    assert problems[0]["actual"] == _sha(b"tampered")[:12]


def test_missing_artifact_is_409(M, client, tmp_path):
    manifest, run_dir = _make_run(M, client, tmp_path)
    art = manifest["artifacts"][0]
    (run_dir / art["rel_path"]).unlink()
    res = _bundle(client, manifest["run_id"])
    assert res.status_code == 409
    assert {"path": art["rel_path"], "status": "missing", "expected": art["sha256"][:12]} in res.json()["detail"]["problems"]


def test_tampered_source_is_409_with_include_source(M, client, tmp_path):
    manifest, run_dir = _make_run(M, client, tmp_path)
    assert _bundle(client, manifest["run_id"]).status_code == 200
    (run_dir / "00_source" / manifest["source_file"]).write_bytes(b"x")
    res = _bundle(client, manifest["run_id"], include_source=1)
    assert res.status_code == 409
    assert res.json()["detail"]["problems"][0]["path"] == f"00_source/{manifest['source_file']}"


def test_path_escaping_run_root_is_refused(M, client, tmp_path):
    manifest, run_dir = _make_run(M, client, tmp_path)
    outside = tmp_path / "secret.txt"
    outside.write_text("secret")
    for evil in ("../../secret.txt", str(outside)):
        for target in (run_dir / "manifest.json", run_dir / "02_jobs" / manifest["job_id"] / "manifest.json"):
            m = json.loads(target.read_text())
            m["artifacts"][0]["rel_path"] = evil
            m["artifacts"][0]["sha256"] = _sha(b"secret")
            target.write_text(json.dumps(m))
        res = _bundle(client, manifest["run_id"])
        assert res.status_code == 409
        assert any(p["status"] == "escapes_run_root" for p in res.json()["detail"]["problems"])


def test_earlier_job_manifests_stay_in_the_bundle(M, client, tmp_path):
    manifest, run_dir = _make_run(M, client, tmp_path)
    body = {"run_id": manifest["run_id"], "roi_quad": manifest["roi_quad"], "branches": ["B9_LENS_GLINT"]}
    job2 = client.post("/api/run", json=body).json()["job_id"]
    for _ in range(600):
        if client.get(f"/api/jobs/{job2}").json()["status"] not in ("queued", "running"):
            break
        time.sleep(0.05)
    # T1.8: the default bundle covers the latest job only; scope=all archives every job.
    zf = zipfile.ZipFile(io.BytesIO(_bundle(client, manifest["run_id"], scope="all").content))
    names = set(zf.namelist())
    assert {f"02_jobs/{manifest['job_id']}/manifest.json", f"02_jobs/{job2}/manifest.json"} <= names
    # Both jobs' artifacts are verified and bundled.
    for jid in (manifest["job_id"], job2):
        m = json.loads(zf.read(f"02_jobs/{jid}/manifest.json"))
        assert all(a["rel_path"] in names for a in m["artifacts"])


def test_b5_clean_image_is_listed_as_exploratory(M, tmp_path):
    run_dir = tmp_path / "run"
    out = run_dir / "02_jobs" / "j" / "branches"
    out.mkdir(parents=True)
    (out / "windowseat_exploratory.png").write_bytes(b"stamped")
    (out / "windowseat_clean_internal.png").write_bytes(b"clean")
    item = {"id": "b5_windowseat", "branch": "B5_WINDOWSEAT", "tier": "EXPLORATORY", "title": "B5",
            "path": out / "windowseat_exploratory.png", "clean_path": out / "windowseat_clean_internal.png"}
    entries = M._artifact_manifest_entries(item, run_dir, "rid")
    clean = [e for e in entries if e["rel_path"].endswith("windowseat_clean_internal.png")]
    assert len(clean) == 1
    assert clean[0]["tier"] == "EXPLORATORY" and clean[0]["sha256"] == _sha(b"clean") and clean[0]["internal"]
