"""G-17 / plan task 34: a silent GPU helper must not hold a job forever."""
import subprocess
import sys
import time

import pytest


def _proc(code):
    return subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, stdin=subprocess.PIPE)


def test_a_helper_that_never_answers_is_stopped_and_raises(M, monkeypatch):
    monkeypatch.setattr(M.VulkanHelper, "REQUEST_TIMEOUT_S", 0.6)
    proc = _proc("import time; time.sleep(30)")
    try:
        t0 = time.monotonic()
        with pytest.raises(RuntimeError, match="no answer"):
            M.VulkanHelper._read_exact(proc, 8)
        assert time.monotonic() - t0 < 5
        proc.wait(timeout=5)
        assert proc.poll() is not None  # it was killed
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.stdout.close()
        proc.stdin.close()


def test_a_helper_that_answers_in_pieces_is_read_whole(M, monkeypatch):
    monkeypatch.setattr(M.VulkanHelper, "REQUEST_TIMEOUT_S", 5)
    code = ("import sys,time; w=sys.stdout.buffer\n"
            "for b in (b'ab', b'cde', b'fgh'):\n"
            "    w.write(b); w.flush(); time.sleep(0.2)\n")
    proc = _proc(code)
    try:
        assert M.VulkanHelper._read_exact(proc, 8) == b"abcdefgh"
    finally:
        proc.wait(timeout=5)
        proc.stdout.close()
        proc.stdin.close()


def test_a_helper_that_exits_early_raises(M, monkeypatch):
    monkeypatch.setattr(M.VulkanHelper, "REQUEST_TIMEOUT_S", 5)
    proc = _proc("import sys; sys.stdout.buffer.write(b'xy'); sys.stdout.buffer.flush()")
    try:
        with pytest.raises(RuntimeError, match="exited unexpectedly"):
            M.VulkanHelper._read_exact(proc, 8)
    finally:
        proc.wait(timeout=5)
        proc.stdout.close()
        proc.stdin.close()
