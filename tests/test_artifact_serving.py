"""T1.7: artifact/bundle downloads hold the run until streamed; internal working files are not served."""

import asyncio

import pytest


@pytest.fixture
def run_id(M, client):
    rid = "20260101T000000Z_abcd1234"
    root = M.RUNS_DIR / rid
    files = {
        "02_jobs/j1/branches/B1/ok.png": b"png",
        "02_jobs/j1/branches/B5_windowseat/raw_ws/frame_0000.png": b"raw",
        "02_jobs/j1/_scratch/store.bin": b"scratch",
        "02_jobs/j1/branches/B1/.hidden.mp4": b"hid",
        "01_exports/.bundle.zip.ab12.part": b"part",
        "00_source/clip.avi": b"src",
    }
    for rel, data in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
    return rid


def test_artifact_served(client, run_id):
    r = client.get(f"/api/runs/{run_id}/02_jobs/j1/branches/B1/ok.png")
    assert r.status_code == 200 and r.content == b"png"


@pytest.mark.parametrize(
    "rel",
    [
        "02_jobs/j1/branches/B5_windowseat/raw_ws/frame_0000.png",
        "02_jobs/j1/_scratch/store.bin",
        "02_jobs/j1/branches/B1/.hidden.mp4",
        "01_exports/.bundle.zip.ab12.part",
        "00_source/clip.avi",
    ],
)
def test_internal_files_are_404(client, run_id, rel):
    assert client.get(f"/api/runs/{run_id}/{rel}").status_code == 404


def test_run_is_held_until_response_finishes(M, client, run_id):
    resp = M.api_serve_artifact(run_id, "02_jobs/j1/branches/B1/ok.png")
    assert M.RUN_USE_COUNTS.get(run_id) == 1
    assert client.delete(f"/api/runs/{run_id}").status_code == 409

    async def drive():
        async def receive():
            return {"type": "http.disconnect"}

        async def send(_msg):
            pass

        scope = {"type": "http", "method": "GET", "headers": [], "extensions": {}}
        await resp(scope, receive, send)

    asyncio.run(drive())
    assert run_id not in M.RUN_USE_COUNTS
    assert client.delete(f"/api/runs/{run_id}").status_code == 200


def test_use_count_released_when_response_is_dropped(M, client, run_id):
    resp = M.api_serve_artifact(run_id, "02_jobs/j1/branches/B1/ok.png")
    assert M.RUN_USE_COUNTS.get(run_id) == 1
    del resp
    import gc

    gc.collect()
    assert run_id not in M.RUN_USE_COUNTS
