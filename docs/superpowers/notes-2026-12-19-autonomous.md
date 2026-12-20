# Autonomous session notes, 2026-12-19

User is away. Instruction: keep completing tracker items and fixing systems, audit
front end and back end, take notes, do not wait for input. Nothing is committed or
pushed in this session (commit 07f3c04 is the last pushed state).

## Plan
1. Browser engine per-branch isolation (tracker finding 21)
2. Browser source re-hash at run start/end (finding 22)
3. Small fixes: B8 "4-24 px" text (finding 6), .gitignore `*/` (finding 1)
4. Memory regression item (scaled measurement)
5. Audit MirrorLab.py and index.html

## Decisions left to the user (not changed)
- b1_lambda default (finding 3): changes forensic results, so not touched.

## Log
- Done: branch isolation (worker + page), tests/js/branch_isolation.test.mjs.
- Done: browser source re-hash + run gate fix, tests in run_attribution.test.mjs.
- Done: B8 ring text; .gitignore; GPU shm leak (tests/test_gpu_shm.py).
- Done: Python memory measurement, scripts in the session scratchpad memrun/ (second server on :8001,
  own runs dir). 1080p 500 frames peak 1067 MB.
- Done: range-past-end refusal (tests/test_range_past_end.py).
- Robustness sweep: browser worker (13 edge cases) and Python API (13 edge cases) with all branches:
  no crashes; B5 fails as expected without VRAM. Only oddity: B10 energy is NaN for a 1 px wide ROI,
  unreachable from the page (64 px minimum).
- The server on :8000 (started earlier for the user) still runs the OLD Python code until restarted.

## Still open
- Browser half of the Memory item (needs a real browser).
- Thousands of frames in a tab: needs compressed or OPFS storage (not started).
- Duplicate source frames page/worker (~2 MB/frame at 960 px).
- docs/2026-12-16-GINGER_AUDIT-Claude.md: read it and triage.

## GINGER audit items (docs/2026-12-16-GINGER_AUDIT-Claude.md)
- G-07: already covered by the workspace "Load" button + _job_from_disk; nothing added.
- G-08, G-13, G-15: done (tests/test_provenance_records.py).
- G-10, G-11, G-12: done (tests/js/evidence_export.test.mjs).
- G-14: by design now: runs/<id>/manifest.json = latest completed job (bundle scope=latest reads it);
  every job's sealed manifest stays in 02_jobs/ and scope=all bundles them. Not changed.
- G-09 (VFR timing): next.

## Real-browser testing (first time for this project)
- Headless Chromium from ~/.cache/ms-playwright (chrome-headless-shell, arm64) runs here; driver + scripts in the
  session scratchpad e2e/ (cdp.mjs, run.mjs, ui.mjs, mem.mjs). Private server on :8001, runs dir in scratchpad.
- Browser engine, 90 frames, all branches: 18 artifacts, 0 console errors, integrity verified, bundle ZIP verifies.
- Python engine via the UI, 40 frames: works; WebM export, report, bundle download OK.
- Found and fixed: preview warnings, overlapping comparator titles, default API URL.
- Still untested: WebGPU (no adapter headless), live capture (no camera), a touch device.

## 15:50 user activity: do not compete
- The user's server on :8000 (OLD code, pid 18587) is running a ~2000 frame job (run 20261219_223419_a90aa229,
  12+ GB). Disk was down to ~6 GB. My :8001 test server is stopped and its runs deleted. Do not restart :8000.
  Avoid full test suites / browser runs while their job is active.
- Memory: Python-mode preview decode fixed (920 -> 346 MB after import). Re-measure with results open when idle.
- Browser engine completed a 500-frame 1080p source by streaming (tab peak 1.8 GB, 1.16 GB with results).

## 2026-12-20
- Tab memory, Python mode, 500 frames 1080p, result open: 1193 MB (577 after import). Target 400 fails.
  Next step if approved: on-demand frame decoding in the comparator (affects loupe, ruler, blink, quad,
  annotations, exports, which all read art.videoFrames[i] synchronously).

## 2026-12-20 viewer rework (requested by the user)
- Done: server frame route + client reel; tests test_video_frames.py, frame_reel.test.mjs; verified in headless Chromium.
- 500x1080p: 1193 -> 585 MB, no decode wait. Remaining: preview frames (~350 MB) keep it above 400 MB.
- Not committed.
