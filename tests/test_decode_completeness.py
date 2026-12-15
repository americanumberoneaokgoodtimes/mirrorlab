"""Silent frame loss: a partial decode must say so (decode_complete, planned_count, missing_indices)."""

import time

import pytest
from conftest import run_job, write_video

N = 120
KEYS = ("planned_count", "missing_indices", "missing_count", "decode_complete", "decode_warning")


def cut(path, fraction=0.55):
    data = path.read_bytes()
    out = path.with_name("cut" + path.suffix)
    out.write_bytes(data[: int(len(data) * fraction)])
    return out


def test_intact_avi_is_complete(M, tmp_path):
    video = write_video(M, tmp_path / "ok.avi", N, 30)
    frames, meta = M.decode_media_frames(video, max_frames=300)
    assert len(frames) == N
    assert meta["decode_complete"] is True
    assert meta["planned_count"] == N
    assert meta["missing_indices"] == [] and meta["missing_count"] == 0
    assert not meta["decode_warning"]


def test_truncated_avi_reports_missing_frames(M, tmp_path):
    video = cut(write_video(M, tmp_path / "full.avi", N, 30))
    frames, meta = M.decode_media_frames(video, max_frames=300)
    assert 0 < len(frames) < N
    assert meta["decode_complete"] is False
    assert meta["planned_count"] == N
    assert meta["missing_count"] == N - len(frames)
    assert meta["missing_indices"] == sorted(set(range(N)) - set(meta["selected_frame_indices"]))
    assert all(isinstance(i, int) for i in meta["missing_indices"])
    assert str(meta["missing_count"]) in meta["decode_warning"]


def test_missing_list_is_capped_but_counted(M, tmp_path, monkeypatch):
    monkeypatch.setattr(M, "MAX_MISSING_INDICES_LISTED", 5)
    video = cut(write_video(M, tmp_path / "full.avi", N, 30))
    _, meta = M.decode_media_frames(video, max_frames=300)
    assert len(meta["missing_indices"]) == 5
    assert meta["missing_count"] > 5


def test_sampled_decode_counts_only_planned_frames(M, tmp_path):
    video = cut(write_video(M, tmp_path / "full.avi", N, 30))
    _, meta = M.decode_media_frames(video, max_frames=10, sampling_mode="autofit")
    assert meta["planned_count"] == 10
    assert meta["decode_complete"] is False
    assert meta["missing_count"] >= 1


def test_analyze_response_carries_decode_state(client, M, tmp_path):
    ok = write_video(M, tmp_path / "ok.avi", 30, 30)
    with ok.open("rb") as fh:
        res = client.post("/api/analyze", files={"file": ("ok.avi", fh, "application/octet-stream")})
    media = res.json()["media"]
    assert media["decode_complete"] is True and media["seek_fallback"] is False
    assert media["planned_count"] == 30 and media["missing_indices"] == []

    bad = cut(write_video(M, tmp_path / "full.avi", N, 30))
    with bad.open("rb") as fh:
        res = client.post("/api/analyze", files={"file": ("cut.avi", fh, "application/octet-stream")})
    media = res.json()["media"]
    assert media["decode_complete"] is False
    assert media["missing_indices"] and media["decode_warning"]
    for key in KEYS:
        assert key in media


def test_job_log_and_manifest_record_the_warning(client, M, tmp_path):
    bad = cut(write_video(M, tmp_path / "full.avi", N, 30))
    with bad.open("rb") as fh:
        analyzed = client.post("/api/analyze", files={"file": ("cut.avi", fh, "application/octet-stream")}).json()
    res = client.post("/api/run", json={
        "run_id": analyzed["run_id"], "roi_quad": analyzed["analysis"]["roi_quad"], "branches": ["B1_HOMOGRAPHY_RPCA"],
    })
    job_id = res.json()["job_id"]
    for _ in range(600):
        job = client.get(f"/api/jobs/{job_id}").json()
        if job["status"] not in ("queued", "running"):
            break
        time.sleep(0.05)
    assert job["status"] == "completed", job["error"]
    assert any("Decode incomplete" in line for line in job["logs"])
    sd = job["manifest"]["source_decode"]
    assert sd["decode_complete"] is False and sd["missing_count"] > 0 and sd["decode_warning"]


def test_job_manifest_for_intact_clip_is_complete(client, M, tmp_path):
    manifest = run_job(client, write_video(M, tmp_path / "ok.avi", 30, 30), ["B1_HOMOGRAPHY_RPCA"])
    sd = manifest["source_decode"]
    assert sd["decode_complete"] is True and sd["missing_count"] == 0 and not sd["decode_warning"]


class ClosedCapture:
    """OpenCV refuses the file, so decode_media_frames falls through to the pure-Python MJPEG parser."""

    def __init__(self, *a, **k):
        pass

    def isOpened(self):
        return False

    def release(self):
        pass


@pytest.fixture
def parser_only(M, monkeypatch):
    monkeypatch.setattr(M.cv2, "VideoCapture", ClosedCapture)


def make_jpeg(M, size, seed):
    img = M.np.random.default_rng(seed).integers(0, 255, (size, size, 3), dtype=M.np.uint8)
    ok, buf = M.cv2.imencode(".jpg", img)
    assert ok
    return buf.tobytes()


def test_mjpeg_small_and_undecodable_frames_are_missing(parser_only, M, tmp_path, monkeypatch):
    parts = [make_jpeg(M, 64, i) for i in range(10)]
    parts[3] = make_jpeg(M, 16, 99)  # under 32 px
    calls = []  # the decoder rejects the 8th indexed JPEG
    path = tmp_path / "clip.mjpg"
    path.write_bytes(b"".join(parts))
    real = M.cv2.imdecode
    monkeypatch.setattr(M.cv2, "imdecode", lambda b, f: None if len(calls.append(1) or calls) == 8 else real(b, f))
    frames, meta = M.decode_media_frames(path, max_frames=300, source_fps=15.0, source_fps_origin="user")
    assert meta["decoder"] == "mjpeg_segment_parser"
    assert meta["decode_complete"] is False
    assert meta["missing_indices"] == [3, 7]
    assert meta["planned_count"] == 10 and len(frames) == 8
    assert "under 32 px" in meta["decode_warning"] and "undecodable" in meta["decode_warning"]


def test_mjpeg_slice_cap_is_reported(parser_only, M, tmp_path, monkeypatch):
    path = tmp_path / "clip.mjpg"
    path.write_bytes(b"".join(make_jpeg(M, 64, i) for i in range(8)))
    monkeypatch.setattr(M, "MAX_MJPEG_SLICES", 4)
    frames, meta = M.decode_media_frames(path, max_frames=300, source_fps=15.0, source_fps_origin="user")
    assert len(frames) == 4
    assert meta["decode_complete"] is False
    assert "index limit" in meta["decode_warning"]


def test_mjpeg_truncated_tail_is_reported(parser_only, M, tmp_path):
    data = b"".join(make_jpeg(M, 64, i) for i in range(8))
    path = tmp_path / "clip.mjpg"
    path.write_bytes(data[: int(len(data) * 0.93)])
    frames, meta = M.decode_media_frames(path, max_frames=300, source_fps=15.0, source_fps_origin="user")
    assert len(frames) < 8
    assert meta["decode_complete"] is False
    assert "truncated" in meta["decode_warning"]


def test_ffmpeg_path_flags_short_output(M, tmp_path, monkeypatch):
    if not M._HAS_FFMPEG:
        pytest.skip("ffmpeg not installed")
    video = write_video(M, tmp_path / "ok.mp4", 60, 30)
    real_cls = M.cv2.VideoCapture

    monkeypatch.setattr(M.cv2, "VideoCapture", ClosedCapture)
    _, meta = M.decode_media_frames(video, max_frames=300)
    assert meta["decoder"] == "ffmpeg_fallback" and meta["decode_complete"] is True
    # the container promises twice as much video as ffmpeg delivers
    monkeypatch.setattr(M, "_ffprobe_video", lambda p: (30.0, 4.0))
    _, meta = M.decode_media_frames(video, max_frames=300)
    assert meta["decode_complete"] is False
    assert meta["planned_count"] > meta["sampled_count"]
    assert meta["missing_count"] == meta["planned_count"] - meta["sampled_count"]
    assert meta["missing_indices"] == []  # ffmpeg does not say which frames
    assert "estimate" in meta["decode_warning"]
    monkeypatch.setattr(M.cv2, "VideoCapture", real_cls)


def overstate_frame_count(M, monkeypatch, extra):
    """The container claims `extra` more frames than it holds (OpenCV counts are approximate)."""
    real_cls = M.cv2.VideoCapture

    class Overstating:
        def __init__(self, *a, **k):
            self._real = real_cls(*a, **k)

        def get(self, prop):
            value = self._real.get(prop)
            return value + extra if prop == M.cv2.CAP_PROP_FRAME_COUNT else value

        def __getattr__(self, name):
            return getattr(self._real, name)

    monkeypatch.setattr(M.cv2, "VideoCapture", Overstating)


MODES = [
    {"frame_step": 1},
    {"max_frames": 10, "sampling_mode": "autofit"},
    {"frame_step": 3},
]


@pytest.mark.parametrize("extra", [1, 2])
@pytest.mark.parametrize("mode", MODES, ids=["step1", "autofit10", "step3"])
def test_overstated_container_count_is_not_loss(M, tmp_path, monkeypatch, extra, mode):
    video = write_video(M, tmp_path / "ok.avi", N, 30)
    overstate_frame_count(M, monkeypatch, extra)
    frames, meta = M.decode_media_frames(video, **{"max_frames": 300, **mode})
    assert meta["decode_complete"] is True
    assert meta["missing_indices"] == [] and meta["missing_count"] == 0
    if meta["container_count_mismatch"] is not None:  # the overshoot is only noticed if a planned frame reaches it
        assert meta["container_count_mismatch"] == {"claimed": N + extra, "delivered": N}
        assert any(f"claims {N + extra} frames but the decoder delivered {N}" in n for n in meta["decode_notes"])
    elif mode == {"frame_step": 1}:
        raise AssertionError("step 1 plans every frame, so the mismatch must be recorded")


@pytest.mark.parametrize("extra", [1, 2])
def test_overstated_count_is_recorded_in_analyze_and_manifest(client, M, tmp_path, monkeypatch, extra):
    overstate_frame_count(M, monkeypatch, extra)
    manifest = run_job(client, write_video(M, tmp_path / "ok.avi", 30, 30), ["B1_HOMOGRAPHY_RPCA"])
    sd = manifest["source_decode"]
    assert sd["decode_complete"] is True
    assert sd["container_count_mismatch"] == {"claimed": 30 + extra, "delivered": 30}


def test_three_missing_trailing_frames_stay_incomplete(M, tmp_path, monkeypatch):
    video = write_video(M, tmp_path / "ok.avi", N, 30)
    overstate_frame_count(M, monkeypatch, 3)
    _, meta = M.decode_media_frames(video, max_frames=300)
    assert meta["decode_complete"] is False
    assert meta["missing_indices"] == [N, N + 1, N + 2]
    assert meta["container_count_mismatch"] is None


def test_truncation_near_the_end_with_overstatement_stays_incomplete(M, tmp_path, monkeypatch):
    video = cut(write_video(M, tmp_path / "full.avi", N, 30))
    overstate_frame_count(M, monkeypatch, 1)
    _, meta = M.decode_media_frames(video, max_frames=300)
    assert meta["decode_complete"] is False and meta["container_count_mismatch"] is None
