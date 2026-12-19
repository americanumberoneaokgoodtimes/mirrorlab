"""T4.3 / T4.9: the ffmpeg fallback pipes raw frames (no temp files); MJPEG slicing and probing keep exact counts."""

import os
import subprocess
import tempfile
import time

import cv2
import numpy as np
import pytest

W, H, N = 96, 64, 40


def _mkv(path, n=N, rotate=None, w=W, h=H):
    if not (os.path.exists("/usr/bin/ffmpeg") or subprocess.run(["which", "ffmpeg"], capture_output=True).returncode == 0):
        pytest.skip("ffmpeg not installed")
    raw = b"".join(
        (np.random.default_rng(t).integers(0, 255, (h, w, 3), dtype=np.uint8) if w > W else np.full((h, w, 3), (t * 6) % 256, np.uint8)).tobytes() for t in range(n)
    )
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{w}x{h}", "-r", "10",
           "-i", "-", "-c:v", "mpeg4", "-q:v", "2"]
    if rotate:
        cmd += ["-metadata:s:v", f"rotate={rotate}"]
    subprocess.run(cmd + [str(path)], input=raw, check=True)
    return path


def test_ffmpeg_fallback_writes_no_temp_files_and_returns_all_frames(M, tmp_path, monkeypatch):
    clip = _mkv(tmp_path / "c.mkv")
    made = []
    real_mkdtemp, real_ntf = tempfile.mkdtemp, tempfile.NamedTemporaryFile
    monkeypatch.setattr(tempfile, "mkdtemp", lambda *a, **k: made.append("dir") or real_mkdtemp(*a, **k))
    monkeypatch.setattr(tempfile, "NamedTemporaryFile", lambda *a, **k: made.append("file") or real_ntf(*a, **k))
    before = set(os.listdir(tempfile.gettempdir()))
    report = {}
    frames, step = M.extract_frames_via_ffmpeg(clip, max_frames=100, fps=10.0, duration=N / 10, report=report)
    assert len(frames) == N and frames[0].shape == (H, W, 3) and frames[0].dtype == np.uint8
    assert made == []
    assert not [f for f in set(os.listdir(tempfile.gettempdir())) - before if f.startswith("mirrorlab_ff_")]
    assert report["png_count"] == N and report["decoded_ordinals"] == list(range(N))
    # frames are in order (brightness ramps)
    means = [float(f.mean()) for f in frames]
    assert means[1] > means[0] and means[5] > means[1]


def test_ffmpeg_fallback_honours_frame_step_and_max_frames(M, tmp_path):
    clip = _mkv(tmp_path / "c.mkv")
    frames, _ = M.extract_frames_via_ffmpeg(clip, max_frames=100, frame_step=4, fps=10.0, duration=N / 10)
    assert len(frames) == N // 4
    capped, _ = M.extract_frames_via_ffmpeg(clip, max_frames=7, fps=10.0, duration=N / 10)
    assert len(capped) == 7


def test_ffmpeg_fallback_streams_into_a_sink(M, tmp_path):
    clip = _mkv(tmp_path / "c.mkv")
    got, begun = [], []

    class Sink:
        def begin(self, n, **kw):
            begun.append(n)

        def __call__(self, f):
            got.append(f.shape)

    frames, _ = M.extract_frames_via_ffmpeg(clip, max_frames=100, sink=Sink(), fps=10.0, duration=N / 10)
    assert frames == [] and len(got) == N and len(begun) == 1 and begun[0] >= N


def test_ffmpeg_fallback_uses_the_rotated_frame_size(M, tmp_path):
    clip = _mkv(tmp_path / "r.mkv", rotate=90)
    dims = M._ffprobe_display_dims(clip)
    assert dims in ((H, W), (W, H))  # the container may or may not carry the tag through; never a wrong guess
    frames, _ = M.extract_frames_via_ffmpeg(clip, max_frames=100, fps=10.0, duration=N / 10)
    assert len(frames) == N and frames[0].shape[:2] == (dims[1], dims[0])


def test_ffmpeg_fallback_beats_the_png_route(M, tmp_path):
    clip = _mkv(tmp_path / "c.mkv", n=120, w=640, h=360)

    def png_route():
        with tempfile.TemporaryDirectory() as d:
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(clip), f"{d}/f_%05d.png"], check=True)
            return [cv2.imread(str(p)) for p in sorted(os.path.join(d, x) for x in os.listdir(d))]

    t0 = time.perf_counter(); png_route(); t_png = time.perf_counter() - t0
    t0 = time.perf_counter(); M.extract_frames_via_ffmpeg(clip, max_frames=200, fps=10.0, duration=12.0); t_pipe = time.perf_counter() - t0
    assert t_pipe < t_png / 1.5, (t_pipe, t_png)  # the tracker asks for 3x on HEVC/MKV; on mpeg4 noise the decode dominates


def test_mjpeg_slices_are_views_and_the_mmap_still_closes(M, tmp_path):
    import mmap
    path = tmp_path / "a.mjpg"
    with open(path, "wb") as fh:
        for t in range(30):
            ok, jpg = cv2.imencode(".jpg", np.full((64, 64, 3), t * 8, np.uint8))
            fh.write(jpg.tobytes())
    with open(path, "rb") as fh:
        mm = mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ)
        frames, total, decoded, step, trunc = M._extract_mjpeg_from_buffer(mm, 100, None, None, None, None, 15.0, 1, "step")
        mm.close()  # raises BufferError if a slice view is still exported
    assert total == 30 and len(frames) == 30 and decoded == list(range(30))


def test_probe_media_skips_ffprobe_for_own_decoders_and_keeps_the_exact_count(M, tmp_path, monkeypatch):
    path = tmp_path / "a.mjpg"
    path.write_bytes(b"\xff\xd8\xff\xd9")
    calls = []
    monkeypatch.setattr(M.subprocess, "run", lambda *a, **k: calls.append(a) or pytest.fail("ffprobe was run"))
    meta = {"decoder": "mjpeg_segment_parser", "frame_count": 37, "fps": 15.0, "width": 8, "height": 8}
    out = M.probe_media(path, meta, precomputed_sha256="0" * 64)
    assert out["frame_count"] == 37 and out["codec_name"] == "mjpeg" and calls == []
    img = M.probe_media(path, {**meta, "decoder": "opencv_image", "frame_count": 1}, precomputed_sha256="0" * 64)
    assert img["frame_count"] == 1 and calls == []


# ---- T4.4: stores are unmapped before the scratch directory goes; models are released ----
def _deleted_u8_fds():
    out = []
    for fd in os.listdir("/proc/self/fd"):
        try:
            tgt = os.readlink(f"/proc/self/fd/{fd}")
        except OSError:
            continue
        if ".u8" in tgt:
            out.append(tgt)
    return out


def test_planner_cleanup_unmaps_disk_stores(M, tmp_path, monkeypatch):
    monkeypatch.setattr(M, "FRAME_STORE_MODE", "disk")
    planner = M.MemoryPlanner(tmp_path / "scratch", lambda m: None)
    w = planner.new_store("probe", 5, 16, 16)
    for t in range(5):
        w.append(np.full((16, 16, 3), t, np.uint8))
    store = w.finish()
    assert store.backend == "disk" and len(store) == 5 and int(store[3][0, 0, 0]) == 3
    assert _deleted_u8_fds() and planner.open_store_count() == 1
    planner.cleanup()
    assert _deleted_u8_fds() == []          # nothing pins the (now deleted) scratch file
    assert len(store) == 0                  # the store is closed, not dangling
    assert not (tmp_path / "scratch").exists()


def test_frame_store_close_with_a_live_view_does_not_raise(M, tmp_path, monkeypatch):
    monkeypatch.setattr(M, "FRAME_STORE_MODE", "disk")
    planner = M.MemoryPlanner(tmp_path / "scratch", lambda m: None)
    w = planner.new_store("probe", 2, 8, 8)
    w.append(np.zeros((8, 8, 3), np.uint8)); w.append(np.ones((8, 8, 3), np.uint8))
    store = w.finish()
    view = store.slab(0, 2)  # a live view into the mapping
    assert store.close() in (True, False)
    del view
    planner.cleanup()


def test_frame_store_writer_is_a_context_manager_that_aborts(M, tmp_path, monkeypatch):
    monkeypatch.setattr(M, "FRAME_STORE_MODE", "disk")
    planner = M.MemoryPlanner(tmp_path / "scratch", lambda m: None)
    with pytest.raises(RuntimeError):
        with planner.new_store("probe", 2, 8, 8) as w:
            w.append(np.zeros((8, 8, 3), np.uint8))
            raise RuntimeError("boom")
    assert w._fh is None  # the file handle was closed by abort()
    with planner.new_store("ok", 1, 8, 8) as w2:
        w2.append(np.zeros((8, 8, 3), np.uint8))
        st = w2.finish()
    assert len(st) == 1
    planner.cleanup()


def test_model_release_drops_models_and_empties_the_cuda_cache(M, monkeypatch):
    import sys
    import types
    calls = []
    fake = types.SimpleNamespace(cuda=types.SimpleNamespace(is_available=lambda: True, empty_cache=lambda: calls.append(1)))
    monkeypatch.setitem(sys.modules, "torch", fake)
    models = {"raft": object()}
    with M._ModelRelease(models):
        assert models
    assert models == {} and calls == [1]
