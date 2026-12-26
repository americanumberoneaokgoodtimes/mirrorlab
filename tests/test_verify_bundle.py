"""T6.7: every bundle carries a standard-library verifier that passes an intact bundle and names what was altered."""
import io
import subprocess
import sys
import zipfile

from conftest import run_job, write_video


def _bundle_zip(M, client, tmp_path, **params):
    video = write_video(M, tmp_path / "clip.avi", n=6, fps=15)
    manifest = run_job(client, video, ["B9_LENS_GLINT"])
    res = client.get(f"/api/runs/{manifest['run_id']}/bundle.zip", params=params)
    assert res.status_code == 200, res.text
    path = tmp_path / "bundle.zip"
    path.write_bytes(res.content)
    return path, manifest


def _verify(script, target, *extra):
    # -I: isolated mode, so nothing from the working directory can shadow a standard-library module.
    return subprocess.run([sys.executable, "-I", str(script), str(target), *extra], capture_output=True, text=True, timeout=60)


def _rewrite(src, dst, change):
    with zipfile.ZipFile(src) as zin, zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as zout:
        for info in zin.infolist():
            data = change(info.filename, zin.read(info.filename))
            if data is not None:
                zout.writestr(info.filename, data)


def test_verifier_is_in_the_bundle_uses_only_the_standard_library_and_passes(M, client, tmp_path):
    path, _ = _bundle_zip(M, client, tmp_path)
    with zipfile.ZipFile(path) as zf:
        script_text = zf.read("verify_bundle.py").decode()
        (tmp_path / "verify_bundle.py").write_text(script_text)
    assert "import" in script_text and "fastapi" not in script_text and "cv2" not in script_text
    res = _verify(tmp_path / "verify_bundle.py", path)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "0 problem(s)" in res.stdout
    assert "source file is not in this bundle" in res.stdout
    # Unzipped folder, running the copy that came with it.
    folder = tmp_path / "unzipped"
    zipfile.ZipFile(path).extractall(folder)
    res = _verify(folder / "verify_bundle.py", folder)
    assert res.returncode == 0, res.stdout + res.stderr


def test_one_altered_byte_is_reported_by_name(M, client, tmp_path):
    path, manifest = _bundle_zip(M, client, tmp_path)
    script = tmp_path / "verify_bundle.py"
    script.write_bytes(zipfile.ZipFile(path).read("verify_bundle.py"))
    victim = manifest["artifacts"][0]["rel_path"]
    bad = tmp_path / "bad.zip"
    _rewrite(path, bad, lambda n, d: bytes([d[0] ^ 1]) + d[1:] if n == victim else d)
    res = _verify(script, bad)
    assert res.returncode == 1
    assert f"FAIL  {victim}  ALTERED" in res.stdout and "1 problem(s)" in res.stdout


def test_missing_file_and_edited_manifest_are_both_caught(M, client, tmp_path):
    path, manifest = _bundle_zip(M, client, tmp_path)
    script = tmp_path / "verify_bundle.py"
    script.write_bytes(zipfile.ZipFile(path).read("verify_bundle.py"))
    victim = manifest["artifacts"][0]["rel_path"]
    gone = tmp_path / "gone.zip"
    _rewrite(path, gone, lambda n, d: None if n == victim else d)
    res = _verify(script, gone)
    assert res.returncode == 1 and f"FAIL  {victim}  MISSING" in res.stdout
    edited = tmp_path / "edited.zip"
    _rewrite(path, edited, lambda n, d: d + b" " if n == "manifest.json" else d)
    res = _verify(script, edited)
    assert res.returncode == 1 and "FAIL  manifest.json  ALTERED" in res.stdout


def test_bundled_source_is_checked_against_source_integrity(M, client, tmp_path):
    path, _ = _bundle_zip(M, client, tmp_path, include_source=1)
    script = tmp_path / "verify_bundle.py"
    script.write_bytes(zipfile.ZipFile(path).read("verify_bundle.py"))
    assert _verify(script, path).returncode == 0
    bad = tmp_path / "bad_src.zip"
    # The source is covered both by CHECKSUMS.sha256 and by source_integrity.json.
    _rewrite(path, bad, lambda n, d: d[:-1] + bytes([d[-1] ^ 1]) if n.startswith("00_source/") else d)
    res = _verify(script, bad)
    assert res.returncode == 1 and "FAIL  00_source/" in res.stdout


def test_bad_usage_exits_2(tmp_path):
    from MirrorLab import VERIFY_BUNDLE_PY  # noqa: PLC0415 - only the constant is needed
    script = tmp_path / "v.py"
    script.write_text(VERIFY_BUNDLE_PY)
    assert _verify(script, tmp_path / "nope").returncode == 2
    assert _verify(script, str(tmp_path), "--key", str(tmp_path / "missing.key")).returncode == 2


def test_empty_manifest_sha_and_non_dict_source_integrity_fail(M, client, tmp_path):
    path, _ = _bundle_zip(M, client, tmp_path, include_source=0)
    script = tmp_path / "verify_bundle.py"
    script.write_bytes(zipfile.ZipFile(path).read("verify_bundle.py"))
    empty_sha = tmp_path / "empty_sha.zip"
    _rewrite(path, empty_sha, lambda n, d: b"" if n == "manifest.sha256" else d)
    res = _verify(script, empty_sha)
    assert res.returncode == 1 and "FAIL  manifest.sha256  EMPTY" in res.stdout
    bad_si = tmp_path / "bad_si.zip"
    _rewrite(path, bad_si, lambda n, d: b"[]" if n == "source_integrity.json" else d)
    res = _verify(script, bad_si)
    assert res.returncode == 1 and "FAIL  source_integrity.json  unreadable" in res.stdout


def test_held_file_response_releases_run_use_on_init_error(M, tmp_path):
    run_id = "20261225_000000_deadbeef"
    M._acquire_run_use(run_id)
    try:
        try:
            M.HeldFileResponse(tmp_path / "does_not_exist.bin", run_id=run_id)
        except RuntimeError:
            pass
        assert not M._is_run_active(run_id)
    finally:
        with M.JOBS_LOCK:
            M.RUN_USE_COUNTS.pop(run_id, None)
