"""N-10: an operator-held key seals the manifest, and verify_bundle.py checks it offline."""

import hashlib
import json
import subprocess
import sys
import zipfile

from conftest import run_job, write_video


def _bundle(M, client, tmp_path, name):
    video = write_video(M, tmp_path / f"{name}.avi", 6, 10)
    manifest = run_job(client, video, ["B1_HOMOGRAPHY_RPCA"])
    res = client.get(f"/api/runs/{manifest['run_id']}/bundle.zip")
    assert res.status_code == 200, res.text
    path = tmp_path / f"{name}.zip"
    path.write_bytes(res.content)
    return path


def _verify(zip_path, *extra, env=None):
    import os
    run_env = {**os.environ, **(env or {})}
    run_env.pop("MIRRORLAB_SEAL_KEY", None)  # only an explicit --key counts in these tests
    with zipfile.ZipFile(zip_path) as zf:
        script = tmp = zip_path.with_suffix(".verify.py")
        tmp.write_bytes(zf.read("verify_bundle.py"))
    return subprocess.run([sys.executable, "-I", str(script), str(zip_path), *extra], capture_output=True, text=True, env=run_env)


def test_sealed_bundle_verifies_with_the_key_and_fails_with_another(M, client, tmp_path, monkeypatch):
    monkeypatch.setattr(M, "SEAL_KEY", b"operator-secret")
    zp = _bundle(M, client, tmp_path, "sealed")
    with zipfile.ZipFile(zp) as zf:
        manifest = zf.read("manifest.json")
        tag = zf.read("manifest.hmac").decode().strip()
    import hmac
    assert tag == hmac.new(b"operator-secret", manifest, hashlib.sha256).hexdigest()

    good = tmp_path / "good.key"
    good.write_bytes(b"operator-secret\n")
    bad = tmp_path / "bad.key"
    bad.write_bytes(b"someone-else")
    ok = _verify(zp, "--key", str(good))
    assert ok.returncode == 0, ok.stdout + ok.stderr
    wrong = _verify(zp, "--key", str(bad))
    assert wrong.returncode == 1 and "SEAL DOES NOT MATCH" in wrong.stdout
    nokey = _verify(zp)
    assert nokey.returncode == 0 and "give --key" in nokey.stdout


def test_a_rewritten_manifest_with_a_matching_sha_file_still_fails_the_seal(M, client, tmp_path, monkeypatch):
    monkeypatch.setattr(M, "SEAL_KEY", b"operator-secret")
    zp = _bundle(M, client, tmp_path, "forged")
    forged = tmp_path / "forged_rewritten.zip"
    with zipfile.ZipFile(zp) as src, zipfile.ZipFile(forged, "w") as dst:
        for item in src.infolist():
            data = src.read(item.filename)
            if item.filename == "manifest.json":
                m = json.loads(data)
                m["source_file"] = "other.avi"
                data = json.dumps(m, indent=2).encode()
            dst.writestr(item.filename, data)
    # an attacker without the key fixes up the plain hashes, but cannot make the seal: re-derive manifest.sha256 and the CHECKSUMS line for the forged manifest
    with zipfile.ZipFile(forged) as zf:
        names = zf.namelist()
        new_manifest = zf.read("manifest.json")
        files = {n: zf.read(n) for n in names}
    sha = hashlib.sha256(new_manifest).hexdigest()
    files["manifest.sha256"] = f"{sha}  manifest.json\n".encode()
    lines = [ln for ln in files["CHECKSUMS.sha256"].decode().splitlines() if not ln.endswith("  manifest.json")]
    lines.append(f"{sha}  manifest.json")
    files["CHECKSUMS.sha256"] = ("\n".join(sorted(lines)) + "\n").encode()
    with zipfile.ZipFile(forged, "w") as zf:
        for n, d in files.items():
            zf.writestr(n, d)
    key = tmp_path / "k"
    key.write_bytes(b"operator-secret")
    plain = _verify(forged)
    assert plain.returncode == 0, "without the key the plain hashes alone are fooled: that is the gap the seal closes"
    sealed = _verify(forged, "--key", str(key))
    assert sealed.returncode == 1 and "SEAL DOES NOT MATCH" in sealed.stdout


def test_unsealed_server_writes_no_seal_and_a_key_given_to_the_verifier_fails(M, client, tmp_path, monkeypatch):
    monkeypatch.setattr(M, "SEAL_KEY", None)
    zp = _bundle(M, client, tmp_path, "plain")
    with zipfile.ZipFile(zp) as zf:
        assert "manifest.hmac" not in zf.namelist()
    key = tmp_path / "k"
    key.write_bytes(b"operator-secret")
    res = _verify(zp, "--key", str(key))
    assert res.returncode == 1 and "MISSING although a key was given" in res.stdout
