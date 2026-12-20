"""The GPU helper's shared-memory files must not pile up in gpu/ (they did: a killed server never ran atexit)."""

import os
import subprocess

import pytest


def test_sweep_removes_only_files_of_dead_processes(M, tmp_path):
    dead = subprocess.Popen(["true"])
    dead.wait()
    stale = tmp_path / f".shm_{dead.pid}_abc123"
    live = tmp_path / f".shm_{os.getpid()}_abc123"
    other = tmp_path / ".shm_notapid"
    for p in (stale, live, other):
        p.write_bytes(b"x")

    M.VulkanHelper._sweep_stale_shm(tmp_path)

    assert not stale.exists()
    assert live.exists() and other.exists()


def test_the_running_helper_leaves_no_named_file(M, monkeypatch):
    monkeypatch.setattr(M, "GPU_MODE", "auto")  # conftest switches the GPU off for the suite
    helper = M.VulkanHelper()
    try:
        helper.ensure_started()
        if helper.status().get("transport") != "shared-memory":
            pytest.skip("no GPU helper with shared memory on this machine")
        helper_dir = M.Path(M.__file__).parent / "gpu"
        assert not list(helper_dir.glob(f".shm_{os.getpid()}_*"))
        frame = M.np.full((64, 96, 3), 120, dtype=M.np.uint8)
        assert helper.b4post(frame, 192, 128, 1.0).shape == (128, 192, 3)  # still works through the unlinked file
    finally:
        helper.close()
