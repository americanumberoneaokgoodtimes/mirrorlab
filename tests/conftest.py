"""Shared fixtures for the MirrorLab backend tests. See tests/README.md."""

import importlib
import os
import platform
import sys
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent

# Must be in place before numpy/cv2 or MirrorLab are imported by any test module.
if platform.machine().lower() in ("aarch64", "arm64"):
    os.environ["OPENBLAS_CORETYPE"] = "ARMV8"
os.environ["MIRRORLAB_GPU"] = "off"
# The developer's own settings must not change what the tests see.
for _name in ("MIRRORLAB_API_TOKEN", "MIRRORLAB_MAX_RUNS_GB", "MIRRORLAB_CORS_ORIGINS", "MIRRORLAB_FRAME_STORE"):
    os.environ.pop(_name, None)
sys.dont_write_bytecode = True
sys.path.insert(0, str(REPO))


def pytest_configure(config):
    config.addinivalue_line(
        "markers", "slow: runs the Node engine alongside Python (over 10 s each); skip with -m 'not slow'")


@pytest.fixture(scope="session")
def M(tmp_path_factory):
    """The MirrorLab module. Importing it creates ./runs, so import from a scratch directory."""
    scratch = tmp_path_factory.mktemp("import_cwd")
    with pytest.MonkeyPatch.context() as mp:
        mp.chdir(scratch)
        module = importlib.import_module("MirrorLab")
    # runs/ in the repository holds real evidence; no test may point at it.
    assert not module.RUNS_DIR.is_relative_to(REPO), f"RUNS_DIR is inside the repository: {module.RUNS_DIR}"
    return module


@pytest.fixture
def client(M, tmp_path, monkeypatch):
    """A TestClient whose run workspaces live under this test's tmp_path."""
    from fastapi.testclient import TestClient

    runs = tmp_path / "runs"
    runs.mkdir()
    monkeypatch.setattr(M, "RUNS_DIR", runs)
    monkeypatch.chdir(tmp_path)
    with TestClient(M.app, base_url="http://127.0.0.1:8000") as test_client:
        yield test_client


FRAME_CODE_BITS = 12


def read_frame_code(frame) -> int:
    """The frame number drawn by write_video(code_frames=True)."""
    return sum(1 << b for b in range(FRAME_CODE_BITS) if frame[0:8, b * 8:b * 8 + 8].mean() > 127)


def write_video(M, path, n, fps, w=160, h=120, code_frames=False) -> Path:
    """Write n deterministic frames (textured wall, dark framed window, one glint) to .avi or .mp4.

    With code_frames the frame number is drawn along the top edge as 12 black/white 8x8 blocks
    (see read_frame_code), so a test can tell which source frame a decoder returned."""
    path = Path(path)
    cv2, np = M.cv2, M.np
    codecs = {".avi": "MJPG", ".mp4": "mp4v"}
    if path.suffix.lower() not in codecs:
        raise ValueError(f"write_video supports {sorted(codecs)}, not {path.suffix!r}")
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*codecs[path.suffix.lower()]), float(fps), (w, h))
    assert writer.isOpened(), f"OpenCV could not open a writer for {path}"
    noise = np.random.default_rng(0).integers(40, 216, (h // 4 + 1, w // 4 + 1, 3), dtype=np.uint8)
    wall = cv2.resize(noise, (w, h), interpolation=cv2.INTER_NEAREST)
    try:
        for i in range(n):
            frame = wall.copy()
            top_left, bottom_right = (w // 5, h // 5), (w * 4 // 5, h * 4 // 5)
            frame[top_left[1]:bottom_right[1], top_left[0]:bottom_right[0]] //= 4
            cv2.rectangle(frame, top_left, bottom_right, (230, 230, 230), 2)
            cv2.circle(frame, (w // 3 + i % (w // 3), h // 2), max(2, h // 30), (255, 255, 255), -1)
            if code_frames:
                for bit in range(FRAME_CODE_BITS):
                    frame[0:8, bit * 8:bit * 8 + 8] = 255 if (i >> bit) & 1 else 0
            writer.write(frame)
    finally:
        writer.release()
    return path


def run_job(client, video, branches, **run_fields) -> dict:
    """Analyze a video, run the branches on the detected ROI and return the completed job's manifest."""
    video = Path(video)
    with video.open("rb") as fh:
        res = client.post("/api/analyze", files={"file": (video.name, fh, "application/octet-stream")})
    assert res.status_code == 200, res.text
    analyzed = res.json()

    body = {
        "run_id": analyzed["run_id"],
        "roi_quad": analyzed["analysis"]["roi_quad"],
        "branches": list(branches),
        **run_fields,
    }
    res = client.post("/api/run", json=body)
    assert res.status_code == 200, res.text
    job_id = res.json()["job_id"]

    deadline = time.monotonic() + 120.0
    while True:
        res = client.get(f"/api/jobs/{job_id}")
        assert res.status_code == 200, res.text
        job = res.json()
        if job["status"] not in ("queued", "running") or time.monotonic() > deadline:
            break
        time.sleep(0.05)
    assert job["status"] == "completed", f"job {job['status']}: {job['error']}\n" + "\n".join(job["logs"])
    return job["manifest"]
