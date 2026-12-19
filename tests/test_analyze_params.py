"""T2.6: /api/analyze validates its query parameters and sanitises the stored file name."""

import pytest


@pytest.mark.parametrize(
    "query",
    ["source_fps=-5", "source_fps=0", "frame_step=999", "frame_step=0", "max_preview_width=5",
     "max_preview_frames=-1", "sampling_mode=bogus"],
)
def test_bad_query_is_a_422_and_creates_no_run(M, client, query):
    res = client.post(f"/api/analyze?{query}", files={"file": ("a.avi", b"x" * 100, "application/octet-stream")})
    assert res.status_code == 422, res.text
    assert not any(M.RUNS_DIR.iterdir())


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("../../.evil\x00.mp4", "evil_.mp4"),
        (".env", "env"),
        ("..", "upload.bin"),
        ("my clip (1).avi", "my_clip__1_.avi"),
        ("C:\\temp\\clip.mov", "clip.mov"),
        ("", "upload.bin"),
        ("ok-name_1.mp4", "ok-name_1.mp4"),
    ],
)
def test_sanitize_upload_name(M, raw, expected):
    assert M.sanitize_upload_name(raw) == expected
