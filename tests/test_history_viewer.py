"""Historic Viewer routes: list a run's files, play its stored source, read the records in the runs root."""

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

RUN_ID = "20260101_000000_abcdef01"


@pytest.fixture
def client(M, tmp_path, monkeypatch):
    runs = tmp_path / "runs"
    run = runs / RUN_ID
    for rel in ("00_source", "02_jobs/j1/branches", "02_jobs/j1/_scratch"):
        (run / rel).mkdir(parents=True)
    writer = cv2.VideoWriter(str(run / "00_source/clip.avi"), cv2.VideoWriter_fourcc(*"MJPG"), 10, (64, 48))
    for i in range(3):
        writer.write(np.full((48, 64, 3), i * 60, np.uint8))
    writer.release()
    (run / "02_jobs/j1/branches/out.png").write_bytes(b"png")
    (run / "02_jobs/j1/_scratch/store.bin").write_bytes(b"x")
    (run / "02_jobs/j1/branches/half.mp4.part").write_bytes(b"x")
    (run / "manifest.json").write_text("{}")
    (runs / "deletions.log").write_text("deleted something\n")
    (runs / "seal.key").write_text("secret")
    (tmp_path / "outside.txt").write_text("not yours")
    (run / "link.txt").symlink_to(tmp_path / "outside.txt")
    monkeypatch.setattr(M, "RUNS_DIR", runs)
    return TestClient(M.app, base_url="http://127.0.0.1")


def test_lists_source_and_artifacts_without_internal_files(client):
    files = client.get(f"/api/runs/{RUN_ID}/files").json()["files"]
    assert sorted(f["path"] for f in files) == ["00_source/clip.avi", "02_jobs/j1/branches/out.png", "manifest.json"]
    assert all(f["size_bytes"] > 0 and f["modified_utc"] for f in files)


def test_serves_the_stored_source_with_ranges_and_frames(client):
    url = f"/api/runs/{RUN_ID}/source/clip.avi"
    assert client.get(url).content.startswith(b"RIFF")
    assert client.get(url, headers={"Range": "bytes=0-3"}).status_code == 206
    params = {"path": "00_source/clip.avi"}
    assert client.get(f"/api/runs/{RUN_ID}/video_info", params=params).json()["count"] == 3
    frame = client.get(f"/api/runs/{RUN_ID}/video_frame", params={**params, "index": 1})
    assert frame.content.startswith(b"\x89PNG")


@pytest.mark.parametrize("name", ["..%2F..%2F..%2Foutside.txt", "%2E%2E", "missing.avi", ".hidden"])
def test_source_route_stays_inside_the_source_folder(client, name):
    assert client.get(f"/api/runs/{RUN_ID}/source/{name}").status_code in (400, 404)


def test_runs_root_lists_and_serves_only_text_records(client):
    assert [f["path"] for f in client.get("/api/runs").json()["root_files"]] == ["deletions.log"]
    assert client.get("/api/runs_root/deletions.log").text == "deleted something\n"
    assert client.get("/api/runs_root/seal.key").status_code == 404


def test_new_routes_need_the_token(M, client, monkeypatch):
    monkeypatch.setattr(M, "API_TOKEN", "s3cret")
    for url in (f"/api/runs/{RUN_ID}/files", f"/api/runs/{RUN_ID}/source/clip.avi", "/api/runs_root/deletions.log"):
        assert client.get(url).status_code == 401
        assert client.get(url, headers={"X-MirrorLab-Token": "s3cret"}).status_code == 200
