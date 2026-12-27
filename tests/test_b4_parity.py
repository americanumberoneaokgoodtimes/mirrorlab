"""B4 uses one method in both engines: run both on the same frames and compare every pixel."""

import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.mark.slow
@pytest.mark.parametrize("n", [3, 12])  # below and above the 3-frame sliding window
def test_python_and_browser_b4_agree_within_3_levels(M, tmp_path, n):
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    np, w, h, sharp = M.np, 96, 64, 0.55
    rng = np.random.default_rng(4)
    base = M.cv2.resize(rng.integers(30, 220, (h // 8, w // 8, 3), dtype=np.uint8), (w, h),
                        interpolation=M.cv2.INTER_CUBIC)
    frames = []
    for t in range(n):
        f = np.clip(base.astype(np.int16) + rng.integers(-6, 7, base.shape), 0, 255).astype(np.uint8)
        f[20:28, 10 + 3 * t:18 + 3 * t] = (240, 230, 200)  # a moving bright patch
        frames.append(f)

    planner = M.MemoryPlanner(tmp_path / "scratch", lambda _m: None)
    _, store = M.run_b4_multiframe_sr(frames, tmp_path / "py", {"b4_sharp": sharp},
                                      keep_store=lambda count, hh, ww: planner.new_store("sr", count, hh, ww))
    py = np.stack([store[i] for i in range(n)]).astype(np.int16)

    src, dst = tmp_path / "in.raw", tmp_path / "out.raw"
    src.write_bytes(np.stack(frames).tobytes())
    helper = Path(__file__).parent / "helpers" / "b4_dump.mjs"
    subprocess.run([node, str(helper), str(src), str(dst), str(w), str(h), str(n), str(sharp)], check=True, timeout=600)
    js = np.frombuffer(dst.read_bytes(), dtype=np.uint8).reshape(py.shape).astype(np.int16)

    diff = np.abs(py - js)
    assert int(diff.max()) <= 3, f"max {int(diff.max())}, mean {float(diff.mean()):.3f}, over 3: {int((diff > 3).sum())}"
