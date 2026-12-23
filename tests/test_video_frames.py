"""On-demand frames of result videos: the right frame by number, in any access order, and only public videos."""

import cv2
import numpy as np
import pytest

from conftest import run_job, write_video


def _decode_all(path):
    cap = cv2.VideoCapture(str(path))
    frames = []
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        frames.append(frame)
    cap.release()
    return frames


def _png(data):
    return cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)


@pytest.fixture
def h264(M, tmp_path):
    """300 frames through the result-video writer (libx264 with B-frames and long GOPs); each frame is distinct."""
    path = tmp_path / "out.mp4"
    rng = np.random.default_rng(3)
    base = cv2.GaussianBlur(rng.integers(0, 255, (96, 160, 3), dtype=np.uint8), (0, 0), 3)
    with M.H264Writer(path, 15.0) as writer:
        for i in range(300):
            frame = base.copy()
            cv2.putText(frame, str(i), (10, 60), cv2.FONT_HERSHEY_SIMPLEX, 1.5, (255, 255, 255), 3)
            writer.write(frame)
    return path


def test_any_access_order_gives_the_same_frame_as_reading_through(M, h264):
    want = _decode_all(h264)
    server = M.VideoFrameServer()
    assert server.info(h264)["count"] == len(want) == 300
    # start, sequential, a long jump, stepping back past the kept window, the last frame, the start again
    for i in [0, 1, 2, 200, 199, 198, 150, 30, 299, 0, 137]:
        got = _png(server.png(h264, i, 2560))
        assert np.array_equal(got, want[i]), f"frame {i}"


def test_frames_are_scaled_down_only_and_the_cache_is_bounded(M, h264):
    server = M.VideoFrameServer()
    server.MAX_CACHE_BYTES = 200_000
    assert _png(server.png(h264, 250, 80)).shape[:2] == (48, 80)
    for i in range(0, 120):
        server.png(h264, i, 2560)
    assert server._bytes <= 200_000 and server._bytes == sum(f.nbytes for f in server._frames.values())


def test_forget_closes_what_a_deleted_run_held(M, h264):
    server = M.VideoFrameServer()
    server.png(h264, 5, 640)
    server.forget(h264.parent)
    assert not server._readers and not server._frames and server._bytes == 0


def test_two_videos_can_be_read_at_once_without_mixing(M, h264, tmp_path):
    import shutil
    from concurrent.futures import ThreadPoolExecutor

    other = tmp_path / "copy.mp4"
    shutil.copy(h264, other)
    want = _decode_all(h264)
    server = M.VideoFrameServer()
    wanted = [(p, i) for i in (0, 1, 2, 90, 91, 250, 40) for p in (h264, other)]
    with ThreadPoolExecutor(8) as pool:
        got = list(pool.map(lambda pi: _png(server.png(pi[0], pi[1], 2560)), wanted))
    for (_, i), frame in zip(wanted, got):
        assert np.array_equal(frame, want[i]), f"frame {i}"


def test_the_routes_serve_only_videos_of_the_run(M, client, tmp_path):
    manifest = run_job(client, write_video(M, tmp_path / "c.mp4", 12, 15.0), ["B1_HOMOGRAPHY_RPCA"])
    run_id = manifest["run_id"]
    video = next(a["video_url"] for a in manifest["artifacts"] if a.get("video_url"))
    rel = video.split(f"/api/runs/{run_id}/")[1]
    info = client.get(f"/api/runs/{run_id}/video_info", params={"path": rel}).json()
    assert info["count"] == 12
    res = client.get(f"/api/runs/{run_id}/video_frame", params={"path": rel, "index": 11})
    assert res.status_code == 200 and res.headers["content-type"] == "image/png"
    assert client.get(f"/api/runs/{run_id}/video_frame", params={"path": rel, "index": 12}).status_code == 404
    # The stored source can be viewed (Historic Viewer), but the artifact route still refuses to hand it out.
    assert client.get(f"/api/runs/{run_id}/video_frame", params={"path": "00_source/c.mp4", "index": 0}).status_code == 200
    assert client.get(f"/api/runs/{run_id}/00_source/c.mp4").status_code == 404
    for bad in ["00_source/nope.mp4", "../../etc/passwd", "manifest.json", "nope.mp4"]:
        assert client.get(f"/api/runs/{run_id}/video_frame", params={"path": bad, "index": 0}).status_code == 404, bad
