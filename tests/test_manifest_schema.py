"""T5.6: both engines write the same manifest keys (the list lives in index.html as MANIFEST_COMMON_KEYS)."""
import re
from pathlib import Path

from conftest import run_job, write_video


def _page_keys():
    html = (Path(__file__).resolve().parent.parent / "index.html").read_text(encoding="utf-8")
    block = re.search(r"const MANIFEST_COMMON_KEYS = \[(.*?)\];", html, re.S).group(1)
    return re.findall(r"'([a-z_0-9]+)'", block)


def test_python_manifest_has_every_common_key(M, client, tmp_path):
    video = tmp_path / "v.avi"
    write_video(M, video, 12, 15)
    manifest = run_job(client, video, ["B9_LENS_GLINT"])
    keys = _page_keys()
    assert len(keys) >= 15
    assert [k for k in keys if k not in manifest] == []
    assert manifest["manifest_schema"] == M.MANIFEST_SCHEMA == 2
    assert manifest["source_mode"] == "upload"


def test_schema_version_is_the_same_in_both_files():
    html = (Path(__file__).resolve().parent.parent / "index.html").read_text(encoding="utf-8")
    py = (Path(__file__).resolve().parent.parent / "MirrorLab.py").read_text(encoding="utf-8")
    assert re.search(r"const MANIFEST_SCHEMA = (\d+);", html).group(1) == re.search(r"^MANIFEST_SCHEMA = (\d+)", py, re.M).group(1)
