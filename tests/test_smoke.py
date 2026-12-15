import re

from conftest import REPO, run_job, write_video


def test_backend_and_page_versions_match(M):
    page = (REPO / "index.html").read_text(encoding="utf-8")
    found = re.search(r"const APP_VERSION = '([^']+)-browser';", page)
    assert found, "index.html has no APP_VERSION constant"
    assert M.APP_VERSION == found.group(1)


def test_lens_glint_job_completes(M, client, tmp_path):
    video = write_video(M, tmp_path / "clip.avi", n=6, fps=15)
    manifest = run_job(client, video, ["B9_LENS_GLINT"])
    assert "B9_LENS_GLINT" in {a["branch"] for a in manifest["artifacts"]}
    # The workspace was created under tmp_path, not under the repository's runs/.
    assert len(list((tmp_path / "runs").iterdir())) == 1
