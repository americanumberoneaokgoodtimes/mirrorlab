from conftest import write_video

OLD = "20200101_000000_deadbeef"


def _old_run(tmp_path, size=4096):
    src = tmp_path / "runs" / OLD / "00_source"
    src.mkdir(parents=True)
    (src / "evidence.avi").write_bytes(b"e" * size)
    return src.parent


def _upload(client, video):
    with video.open("rb") as fh:
        return client.post("/api/analyze", files={"file": (video.name, fh, "application/octet-stream")})


def _quota(M, monkeypatch, nbytes, action=None):
    monkeypatch.setattr(M, "MAX_RUNS_GB", nbytes / 1024**3)
    if action:
        monkeypatch.setattr(M, "QUOTA_ACTION", action)


def test_default_quota_action_is_refuse(M):
    assert M.QUOTA_ACTION == "refuse"


def test_quota_refuses_upload_and_keeps_existing_run(M, client, tmp_path, monkeypatch):
    old = _old_run(tmp_path)
    _quota(M, monkeypatch, 2048)  # below current usage
    res = _upload(client, write_video(M, tmp_path / "clip.avi", n=4, fps=15))
    assert res.status_code == 507
    detail = res.json()["detail"]
    assert "limit" in detail and "--max-runs-gb" in detail and "prune" in detail
    assert (old / "00_source" / "evidence.avi").read_bytes() == b"e" * 4096
    assert [p.name for p in (tmp_path / "runs").iterdir()] == [OLD]  # no new run directory left behind
    assert not (tmp_path / "runs" / "deletions.log").exists()


def test_quota_refusal_after_store_removes_only_new_run(M, client, tmp_path, monkeypatch):
    old = _old_run(tmp_path, size=100)
    video = write_video(M, tmp_path / "clip.avi", n=4, fps=15)
    _quota(M, monkeypatch, 100 + video.stat().st_size // 2)
    # Hide the Content-Length hint so only the post-store check can refuse.
    real = M._quota_refusal
    monkeypatch.setattr(M, "_quota_refusal", lambda incoming=0: real(0))
    res = _upload(client, video)
    assert res.status_code == 507
    assert [p.name for p in (tmp_path / "runs").iterdir()] == [OLD]
    assert old.is_dir()


def test_prune_action_deletes_oldest_and_logs(M, client, tmp_path, monkeypatch):
    _old_run(tmp_path)
    video = write_video(M, tmp_path / "clip.avi", n=4, fps=15)
    _quota(M, monkeypatch, video.stat().st_size + 2048, "prune")
    res = _upload(client, video)
    assert res.status_code == 200, res.text
    assert res.json()["pruned_runs"] == [OLD]
    assert not (tmp_path / "runs" / OLD).exists()
    fields = (tmp_path / "runs" / "deletions.log").read_text().strip().split("\t")
    assert fields[1:] == [OLD, "quota_prune", "4096"]
    assert fields[0].endswith("Z")


def test_api_delete_is_logged(M, client, tmp_path):
    _old_run(tmp_path)
    assert client.delete(f"/api/runs/{OLD}").status_code == 200
    fields = (tmp_path / "runs" / "deletions.log").read_text().strip().split("\t")
    assert fields[1:] == [OLD, "api_delete", "4096"]


def test_no_quota_means_no_refusal(M, client, tmp_path):
    _old_run(tmp_path)
    assert M.MAX_RUNS_GB is None
    assert _upload(client, write_video(M, tmp_path / "clip.avi", n=4, fps=15)).status_code == 200


def test_size_walk_runs_outside_jobs_lock(M, client, tmp_path, monkeypatch):
    _old_run(tmp_path)
    real = M._dir_size_bytes

    def checked(root):
        assert not M.JOBS_LOCK.locked(), "size walk must not hold JOBS_LOCK"
        return real(root)

    monkeypatch.setattr(M, "_dir_size_bytes", checked)
    assert client.delete(f"/api/runs/{OLD}").status_code == 200
    assert (tmp_path / "runs" / "deletions.log").read_text().strip().endswith("\t4096")
