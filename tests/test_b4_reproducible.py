"""N-01: B4 must give the same bytes on every run, whatever the thread scheduling, when a GPU takes part."""

import hashlib
import threading
import time

import numpy as np


class FakeGpu:
    """Stands in for the Vulkan helper: slightly different from the CPU result (as the real one is) and slow enough
    that the scheduler would, with a greedy 'whoever finds it idle' policy, hand it a different set of frames each run."""

    def __init__(self, M):
        self.M = M
        self.indices = []
        self.lock = threading.Lock()

    def kernel_enabled(self, name):
        return True

    def label(self):
        return "FakeGPU"

    def disable_kernel(self, *a):
        raise AssertionError("the fake GPU must not fail")

    def b4post(self, blended, w, h, sharp):
        time.sleep(0.004 * (1 + int(blended.sum()) % 3))  # jittery latency
        res = self.M._b4_post_cpu(blended, w, h, sharp).astype(np.int16) + 1
        return np.clip(res, 0, 255).astype(np.uint8)


def _frames(n=40, h=48, w=64):
    rng = np.random.default_rng(5)
    base = rng.integers(30, 220, (h, w, 3), dtype=np.uint8)
    return [np.clip(base.astype(np.int16) + rng.integers(-6, 7, base.shape), 0, 255).astype(np.uint8) for _ in range(n)]


def _run(M, monkeypatch, tmp_path, name, frames):
    gpu = FakeGpu(M)
    monkeypatch.setattr(M, "GPU", gpu)
    res, _ = M.run_b4_multiframe_sr(frames, tmp_path / name, {"b4_sharp": 0.55}, fps=10.0)
    digest = hashlib.sha256(open(res[0]["video_path"], "rb").read()).hexdigest()
    return digest, res[0]["metrics"]


def test_same_input_same_bytes_with_a_gpu(M, monkeypatch, tmp_path):
    frames = _frames()
    runs = [_run(M, monkeypatch, tmp_path, f"r{i}", frames) for i in range(4)]
    assert len({d for d, _ in runs}) == 1, [d[:10] for d, _ in runs]
    metrics = runs[0][1]
    assert metrics["reproducible"] is True
    expected_gpu = sum(1 for i in range(len(frames)) if i % M.B4_GPU_PERIOD in M.B4_GPU_SLOTS)
    assert f"GPU {expected_gpu} / CPU {len(frames) - expected_gpu} frames" in metrics["compute"]
    assert "mod" in metrics["gpu_assignment"]


def test_cpu_only_is_still_labelled_reproducible(M, monkeypatch, tmp_path):
    class Off(FakeGpu):
        def kernel_enabled(self, name):
            return False
    monkeypatch.setattr(M, "GPU", Off(M))
    res, _ = M.run_b4_multiframe_sr(_frames(12), tmp_path / "cpu", {}, fps=10.0)
    assert res[0]["metrics"]["reproducible"] is True
    assert res[0]["metrics"]["gpu_assignment"] == "all frames on the CPU"
