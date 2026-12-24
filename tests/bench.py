"""Timing of the Python engine's branches on a synthetic clip (G-17 / plan task 39). Not a test: pytest does not collect it.

    OPENBLAS_CORETYPE=ARMV8 /usr/bin/python tests/bench.py [--frames 48] [--width 480] [--height 270] [--repeat 1]

Each row is one job (B1 plus the branch) run through the real API. Seconds and peak private MB come from the
manifest's own `resource_usage.stages`, so they are what a user's run reports. Wall-clock on a phone swings with
other apps and thermal throttling (CLAUDE.md): compare two code versions on the same input in one session, take the
minimum of --repeat runs, and never compare numbers across devices.
"""
import argparse
import os
import platform
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
if platform.machine().lower() in ("aarch64", "arm64"):
    os.environ.setdefault("OPENBLAS_CORETYPE", "ARMV8")
os.environ["MIRRORLAB_GPU"] = "off"
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tests"))

BRANCHES = [
    ("B1", ["B1_HOMOGRAPHY_RPCA"]),
    ("B2", ["B1_HOMOGRAPHY_RPCA", "B2_OPTICAL_FLOW"]),
    ("B4", ["B1_HOMOGRAPHY_RPCA", "B4_MULTIFRAME_SR"]),
    ("B6", ["B1_HOMOGRAPHY_RPCA", "B6_UNCERTAINTY_MAP"]),
    ("B8", ["B1_HOMOGRAPHY_RPCA", "B8_GHOST_DECONV"]),
]
# B8 given a manual offset: on this clip automatic detection finds none, and a skipped branch would time nothing.
PARAMS = {"B8": {"b8_dx": 6, "b8_dy": 3}}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--frames", type=int, default=48)
    ap.add_argument("--width", type=int, default=480)
    ap.add_argument("--height", type=int, default=270)
    ap.add_argument("--repeat", type=int, default=1)
    args = ap.parse_args()

    work = Path(tempfile.mkdtemp(prefix="mirrorlab_bench_"))
    os.chdir(work)  # importing MirrorLab creates ./runs
    import importlib
    from fastapi.testclient import TestClient
    M = importlib.import_module("MirrorLab")
    import logging
    logging.disable(logging.INFO)  # the job log would bury the table
    from conftest import write_video  # the tests' deterministic clip writer

    video = write_video(M, work / "bench.avi", args.frames, 15, w=args.width, h=args.height)
    assert not M.RUNS_DIR.resolve().is_relative_to(REPO), "the benchmark must not write into the repository runs/"
    client = TestClient(M.app, base_url="http://127.0.0.1:8000")
    print(f"clip {args.frames} frames {args.width}x{args.height}, repeat {args.repeat}, host {platform.machine()}")
    print(f"{'branch':<7}{'stage seconds (min of runs)':<44}{'peak private MB':>16}")
    for label, branches in BRANCHES:
        best: dict[str, float] = {}
        peak = 0.0
        for _ in range(args.repeat):
            with video.open("rb") as fh:
                analyzed = client.post("/api/analyze", files={"file": (video.name, fh, "application/octet-stream")}).json()
            job = client.post("/api/run", json={"run_id": analyzed["run_id"], "roi_quad": analyzed["analysis"]["roi_quad"], "branches": branches, "params": PARAMS.get(label, {})}).json()["job_id"]
            t0 = time.monotonic()
            while True:
                st = client.get(f"/api/jobs/{job}").json()
                if st["status"] not in ("queued", "running"):
                    break
                if time.monotonic() - t0 > 900:
                    raise SystemExit("job timed out")
                time.sleep(0.2)
            if st["status"] != "completed":
                raise SystemExit(f"{label} {st['status']}: {st['error']}")
            usage = st["manifest"]["resource_usage"]
            for s in usage["stages"]:
                best[s["stage"]] = min(best.get(s["stage"], 1e9), s["seconds"])
            peak = max(peak, usage.get("peak_private_mb") or 0.0)
        own = [(k, v) for k, v in best.items() if not k.startswith("B1")]
        b1 = sum(v for k, v in best.items() if k.startswith("B1"))
        text = f"B1 {b1:.1f}" + "".join(f"; {k} {v:.1f}" for k, v in own)
        print(f"{label:<7}{text:<44}{peak:>16.0f}")
    print(f"(work dir {work}; delete it when done)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
