"""T3.6: B5 samples evenly over the whole clip (not the first 24 frames), records which, and cleans up."""

import numpy as np

FAKE_WS = '''
import argparse, pathlib, shutil
ap = argparse.ArgumentParser()
ap.add_argument("--input-dir"); ap.add_argument("--output-dir")
a = ap.parse_args()
for p in sorted(pathlib.Path(a.input_dir).glob("*.png")):
    shutil.copy(p, pathlib.Path(a.output_dir) / p.name)
'''


def _frames(n):
    # frame i has a uniform colour whose blue channel encodes i, so the source index can be read back
    return [np.full((32, 48, 3), (i, 10, 10), np.uint8) for i in range(n)]


def test_even_sampling_records_indices_and_cleans_up(M, tmp_path, monkeypatch):
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "windowseat_inference.py").write_text(FAKE_WS)
    monkeypatch.setenv("MIRRORLAB_WINDOWSEAT_DIR", str(ws))
    kf = tmp_path / "kf"
    kf.mkdir()
    out = tmp_path / "b5"
    arts, clean = M.run_b5_windowseat(
        kf, out, {"free_vram_gb": 40.0}, {"b5_max_frames": 10, "b5_strength": 1.0},
        video_frames=_frames(60), fps=10.0,
    )
    m = arts[0]["metrics"]
    assert m["source_frames"] == 60 and m["frames_processed"] == 10 and m["subsampled"] is True
    assert m["sampled_indices"][0] == 0 and m["sampled_indices"][-1] == 59
    assert len(set(m["sampled_indices"])) == 10
    # the processed frames really are those source frames (blue channel == source index)
    assert [int(f[0, 0, 0]) for f in clean] == m["sampled_indices"]
    assert not (out / "seq_in").exists() and not (out / "raw_ws").exists()


def test_short_clip_is_not_subsampled(M, tmp_path, monkeypatch):
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "windowseat_inference.py").write_text(FAKE_WS)
    monkeypatch.setenv("MIRRORLAB_WINDOWSEAT_DIR", str(ws))
    kf = tmp_path / "kf"
    kf.mkdir()
    arts, clean = M.run_b5_windowseat(
        kf, tmp_path / "b5", {"free_vram_gb": 40.0}, {"b5_strength": 1.0}, video_frames=_frames(8), fps=10.0
    )
    assert arts[0]["metrics"]["subsampled"] is False
    assert len(clean) == 8
