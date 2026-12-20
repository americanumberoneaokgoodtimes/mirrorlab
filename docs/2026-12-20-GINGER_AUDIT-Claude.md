# MirrorLab 0.9.3: Second Field-Readiness Audit and Remediation Tracker

Audit date: 2026-12-20. Auditor: Claude (Sonnet 5.5). Branch `audit-fixes`, HEAD `07f3c04` plus a large uncommitted working tree.
Follows `docs/2026-12-16-GINGER_AUDIT-Claude.md` (items G-01 to G-17). This file uses the prefix **N-** so the two trackers
do not collide. Nothing in the code was changed by this audit; the only files written are this tracker and throwaway
scripts in the session scratchpad.

## 1. Scope, method and limits

**Read in full (this pass):** the security stack (`HostGuardMiddleware`, `OriginGuardMiddleware`, `api_token_guard`,
`UploadSizeLimitMiddleware`, `configure_security`), every route from `/api/analyze` to `main()`
(`MirrorLab.py` 7975 to 8878), `execute_job`, `RunRequest`, run-directory safety, quota and deletion helpers,
source-integrity helpers, `ram_gate` / `estimate_decode_bytes`, the evidence-bundle writer and `verify_bundle.py`,
`probe_hardware`, and the page's Python-engine run loop (`runPipelineOnPythonBackend`), cancel handler,
`getApiHeaders` and settings persistence.

**Not re-read in full:** the B1 to B12 numerical internals of both engines (`MirrorLab.py` 3000 to 7200,
`CV_WORKER_SOURCE`), `gpu/`, the import modal and decoders in the page, the comparator and report code. Their
status below rests on the passing tests, the 2026-12-16 audit, and the experiments in section 2. The two source files
are about 8.9k and 12.3k lines; a line-by-line read of both was not completed in this session. **This is not a proof
of correctness.**

**Evidence tags:** [R] reproduced by running code. [C] confirmed by reading code. [S] suspected, reproduce first.
**Severity:** P0 wrong or altered evidence, data loss, dead tool. P1 forensic validity, provenance, or a job the user
cannot control. P2 functional bug or robustness. P3 polish and performance.

## 2. What was executed

| Check | Result |
|---|---|
| `python -m py_compile MirrorLab.py` | passes |
| `node --check` on the extracted page script (570,572 chars, one inline script) | passes |
| `node --test tests/js/` | **303 of 303 pass** (63 s) |
| `OPENBLAS_CORETYPE=ARMV8 /usr/bin/python -m pytest tests -q` | all pass (299 result dots, no `F`/`E`/`s`) |
| Version sync (`APP_VERSION`, page `<title>`, `0.9.3-browser`) | in sync; one leftover `0.9.2` string is the settings-migration key |
| Rotated clip (`display_rotation 90`, 640x360 source) through `decode_and_analyze` | width/height reported 360x640 (display orientation), ROI valid; consistent with browser `<video>` |
| **Run-to-run determinism, CPU path** (40-frame jittered clip, B1 B2 B4 B6 B7 B9 B10 B11 B12, same run twice) | **26 of 26 artifacts byte-identical**, videos included. Good. |
| **Run-to-run determinism, GPU on** (48 frames 1280x720, B1 + B4, same run four times) | **B4 video: four different SHA-256 values.** See N-01. |
| Cold `GET /api/health` cost (`import torch` inside `probe_hardware`) | about 2.8 s on this device |
| Server state at audit start | no MirrorLab process running; 15 GB RAM total, 5.4 GB available; **17 GB free of 936 GB (99% used)** |

**Still not executed anywhere:** WebGPU, live capture, a touch device, RAFT, Retinexformer and WindowSeat weights,
any real footage, the Vulkan helper on a multi-hour job. Detector thresholds (B8, B9) are tuned on synthetic clips only.

## 3. Summary

| ID | Sev | Ev | Title | Status |
|---|---|---|---|---|
| N-01 | P1 | R | B4 output is not reproducible when the GPU takes part (GPU/CPU split varies per run) | **Fixed** 2026-12-20 |
| N-02 | P1 | C | A Python-mode job can be orphaned: no cancel, no re-attach, and it blocks the single worker slot | **Fixed** 2026-12-20 (verified in headless Chromium) |
| N-03 | P1 | C | All work since `07f3c04` is uncommitted (12 modified, 11 untracked files, +1074 / -137 lines) | **Committed locally** 2026-12-20 (three commits on `audit-fixes`); not pushed |
| N-04 | P1 | C | No free-disk check for upload, run or export; the host disk is at 99% | **Fixed** 2026-12-20 |
| N-05 | P2 | C | Quota `prune` can delete every other run and still not reach the limit | **Fixed** 2026-12-20 |
| N-06 | P2 | C | Run parameters are not range-checked; the manifest can record values the engine did not use | **Fixed** 2026-12-20 (Python API; the browser engine reads the same bounded sliders) |
| N-07 | P2 | C | A missing or corrupt `source_integrity.json` silently becomes "unverified" and the job runs | **Fixed** 2026-12-20 (corrupt refuses; missing runs with a visible warning) |
| N-08 | P2 | C | Re-import, ROI re-analysis and window export read the source without re-verifying its hash | **Fixed** 2026-12-20 |
| N-09 | P2 | C | Deleting a run can half-fail: hidden `.deleting-*` directory, logged as deleted, never swept | **Fixed** 2026-12-20 |
| N-10 | P2 | C | The evidence bundle is self-attesting; nothing anchors the manifest hash outside the ZIP | **Fixed** 2026-12-20: the manifest SHA-256 is logged, returned and shown; an optional HMAC seal (`MIRRORLAB_SEAL_KEY`, `manifest.hmac`, `verify_bundle.py --key`) covers rewritten archives |
| N-11 | P3 | C | `/api/health` re-probes torch on every call and reports no disk figures | **Fixed** 2026-12-20 (probe warmed at start; disk fields added) |
| N-12 | P3 | C | B6 with B5 materialises full frames in a Python list (breaks the streaming rule) | **Fixed** 2026-12-20 (`IndexedFrames`) |
| N-13 | P3 | C | Documentation drift (`CLAUDE.md` line counts, plan status column, `tests/README.md` run command) | **Mostly fixed** 2026-12-20 (`CLAUDE.md`); the 2026-12-14 plan's status column is still stale |
| N-14 | P2 | C | Poll loop gives up after about 16 s of connection trouble | **Fixed** 2026-12-20 (10 minutes, with a visible "connection lost" log) |
| N-15 | P2 | R | The page showed "HTTP 409" / raw JSON for refused ROI re-scans, window exports and run submissions (the new 507, 409 and 422 messages never reached the user) | **Fixed** 2026-12-20 (`httpErrorText`) |
| N-16 | P3 | S | One B1 `stabilized_mirror.mp4` differed once, on the first of four runs in a fresh process; 18 later runs were identical | Open: not reproduced, watch for it |

Carried over from the 2026-12-16 audit: G-03 is now resolved (`tests/test_b1_rpca.py` and
`tests/js/b1_rpca.test.mjs` are tracked). G-17 (earlier plan tasks T15, T19, T20, T22 to T39) is still a verification
pass nobody has recorded; it is not repeated here.

## 4. Tasks

### N-01 (P1 [R]): B4 output is not reproducible when the GPU takes part
**Where:** the hybrid B4 post-filter (`VulkanHelper.b4post`, the B4 frame scheduler; CLAUDE.md: "the CPU thread pool
hands frames to the GPU whenever it is idle").
**Evidence:** `MIRRORLAB_GPU=on`, one 1280x720 48-frame clip, the same run submitted four times. The B4 result log reads
"GPU 18 / CPU 30", "GPU 19 / CPU 29", "GPU 20 / CPU 28", "GPU 19 / CPU 29". The four
`multiframe_sr_2x.mp4` SHA-256 values all differ (`fde9b3e06c`, `9fb7c1aded`, `8580dfe6c0`, `171f6dd893`). The startup
self-test itself reports `max_abs_diff: 2` between GPU and CPU. With the GPU off, every artifact was byte-identical across
runs. The other 12 artifacts in the GPU run were identical.
**Problem:** the same source, ROI and parameters give different bytes depending on scheduling luck. An examiner who
re-runs an analysis to check it cannot reproduce the hash in the sealed manifest. The manifest does record the
GPU/CPU frame counts but not which frames went where, so the output cannot be reconstructed either.
**Fix (pick one, then record it in the manifest):**
1. Deterministic assignment: decide the device per frame index before the run (for example a fixed ratio from the
   self-test, or index parity), not by who is idle. Same split every run, so bytes repeat on the same machine.
2. Make the GPU kernel bit-identical to the CPU path (the 2/255 difference is the obstacle).
3. Forensic mode forces CPU for B4 and the GPU stays for Preview; `manifest.hardware.gpu_compute` and the artifact
   metrics state `reproducible: true|false`.
Whatever is chosen: record the per-frame device list (or the rule) in `metrics`.
**Test:** extend `tests/test_gpu_startup.py` or add `tests/test_b4_reproducible.py`: run the same job twice with the GPU
enabled and assert equal `video_sha256` (skipped when the helper is not built). Keep the CPU-only equality test as the
regression guard (the experiment script is in the scratchpad: `determinism.py`).
- [ ] Choose option. [ ] Implement. [ ] Manifest note. [ ] Tests. [ ] CHANGELOG.

### N-02 (P1 [C]): A Python-mode job can be orphaned, and an orphan blocks everything
**Where:** `runPipelineOnPythonBackend` (`index.html` 8818 to 8925), the `btn-cancel-job` handler (12267), the job
poll, `JOB_SLOTS = 1` default.
**Problem (three parts, all confirmed in code):**
1. The poll loop retries only five times with back-offs of 0.8, 1.5, 3, 5 and 6 s (about 16 s). A phone that sleeps, a
   Wi-Fi hop or a throttled background tab longer than that ends the loop with an error.
2. The `finally` block then sets `state.activeJobId = null` and hides the Cancel button. The server job keeps running
   (jobs are cooperative threads; nothing cancels them when the client disappears). `/api/jobs/{id}/cancel` is called from
   exactly one place, the button, so there is no other path.
3. Nothing persists the job id. Reloading the tab, or the browser discarding it, loses the only handle.
   Because the default is one worker slot, the next run shows "Queued (waiting for worker slot)" for as long as the
   orphan runs. Notes from 2026-12-19 record a 2000-frame job of 12 GB that took hours.
`GET /api/runs` has an `active` flag per run, and the Remote Workspaces "Load" restores finished results, but neither
can cancel or re-attach to a running job.
**Fix:**
- Poll with no fixed give-up: keep trying with capped back-off (for example 10 s) for several minutes, show
  "connection lost, job still running on the server", and only then stop polling, never hiding Cancel.
- Keep Cancel visible until the job is terminal or the user confirms it is gone. Keep `activeJobId` after a poll failure.
- Persist `{run_id, job_id}` in `sessionStorage`; on page load, if present, offer "Re-attach to job".
- Server: `GET /api/jobs?active=1` (ids, run ids, status, progress) so the page can discover running jobs without a
  stored id, and show a banner "A job is running on this server".
- Optionally: a job with no poll for N minutes is flagged `abandoned` in the log (not cancelled automatically; the user
  decides).
**Test:** JS: stub `fetch` to fail 8 times then succeed, assert the loop survives, Cancel stays visible and the job id is
kept. Python: `GET /api/jobs?active=1` lists a queued and a running job.
- [ ] Longer poll window. [ ] Cancel stays visible. [ ] Persist and re-attach. [ ] Active-jobs endpoint. [ ] Tests.

### N-03 (P1 [C]): The working tree holds the only copy of the recent work
`git status` shows 12 modified files (+1074 / -137 lines: `MirrorLab.py`, `index.html`, `CHANGELOG.md`, `CLAUDE.md`,
the tracker, tests) and 11 untracked files (the 2026-12-16 audit, the autonomous notes, 3 JS tests, 6 Python tests).
These contain the viewer rework, browser branch isolation, the source re-hash, G-08 to G-15 and the GPU shared-memory
leak fix. The device is a phone at 99% disk use. One failed disk, `git checkout .` or `git clean` loses them.
**Fix:** commit in logical pieces (page, backend, tests, docs) after the checklist in section 7 is green. This audit does
not commit or push on its own; it needs your decision.
- [ ] Review the diff. [ ] Commit. [ ] Push if you want an off-device copy.

### N-04 (P1 [C]): No free-disk check anywhere
**Where:** `api_analyze` and `_store_upload`, `api_run`, `api_export_window_video`, the `_quota_refusal` helper. The only
`shutil.disk_usage` call is in `MemoryPlanner.new_store` (scratch memmaps). The runs quota is off unless
`--max-runs-gb` is given.
**Problem:** an out-of-space error in the middle of a job leaves half-written branch folders and an `error` job; an
out-of-space error in the middle of an upload is reported as HTTP 422 "Media analysis failed: [Errno 28]" and the upload
is discarded. This host has 17 GB free and has already produced a 12 GB run.
**Fix:**
- `/api/health` returns `disk_free_gb` for the runs directory.
- `api_analyze`: refuse with HTTP 507 before writing when `declared > free - reserve` (reserve configurable, default 2 GB
  or 5%); catch `OSError(ENOSPC)` in `_store_upload` and answer 507 with the numbers.
- `api_run`: estimate output size (frames x output pixels x branches x video bytes per pixel, plus scratch) and refuse or
  warn when it exceeds free space; the page shows the estimate next to the RAM gate.
- `api_export_window_video`: same check.
- A job that hits ENOSPC says so by name in `error` and keeps the manifest of what completed.
**Test:** monkeypatch `shutil.disk_usage` to report 100 MB free and assert 507 on upload and run; simulate `OSError(28)`
in `_store_upload`.
- [ ] Health field. [ ] Upload check. [ ] Run estimate. [ ] ENOSPC message. [ ] Tests.

### N-05 (P2 [C]): Quota `prune` can delete everything and still fail
**Where:** `_enforce_runs_disk_quota`. It totals every run including the one just uploaded, sorts the others oldest
first, and deletes until the total is under the limit, skipping `exclude_run_id`.
**Problem:** if the new upload alone is larger than the limit, the total never gets under it, so every inactive older
run is deleted (source media included) and the quota is still exceeded. The deletions are logged, but they cannot be
undone. The default action (`refuse`) is safe; `--quota-action prune` is the exposed one.
**Fix:** compute first: `limit - size(excluded run)`; if the prunable runs cannot free that much, prune nothing and
refuse with 507. Also prune only as much as needed (already the case once reachable).
**Test:** limit 100 MB, existing runs of 30 MB x 2, upload of 150 MB: assert nothing is deleted and the response is 507.
- [ ] Pre-check. [ ] Test. [ ] CHANGELOG.

### N-06 (P2 [C]): Parameters are not range-checked and the manifest can disagree with what ran
**Where:** `RunRequest.validate_params` checks only "is a finite number" (and whole numbers for integer keys). The
manifest writes `"parameters": req.params` as received, while `time_range_sec.frame_step` is
`max(1, min(30, int(params["frame_step"])))`.
**Problem:** `frame_step: 0` or `-5`, `b1_frames: -3`, `b4_sharp: 1e9`, `b10_gain: 1e12`, `b9_sensitivity: 0`,
`b1_lambda: -1` are accepted. Some are clamped later (so the manifest's `parameters` says 0 while the clamped value was
used), some run and produce meaningless output. Enumerated values (`analysis_res`, `b1_anchor`, `b6_candidate`,
`sampling_mode`, `b1_display`-style switches) and unknown keys are passed through untouched. The page's sliders keep
people inside sane ranges; the API, a stale saved preset and any scripted client do not.
**Fix:** a table of `{key: (type, min, max, allowed)}` shared by validation and the manifest; reject out-of-range values
with a 422 naming the key; reject unknown keys (or record them under `ignored_parameters`); write the **effective**
values to the manifest (`parameters_effective`) next to what was sent. Mirror the table in the browser engine.
**Test:** parametrised 422 cases; effective values equal what the engine used.
- [ ] Table. [ ] Validation. [ ] `parameters_effective`. [ ] Tests, both engines.

### N-07 (P2 [C]): Missing or damaged integrity record downgrades silently
**Where:** `check_source_integrity`. If `source_integrity.json` cannot be read or parsed, or has no `sha256`, the status is
`unverified` and the job proceeds.
**Problem:** deleting or truncating that one small file (a sync tool, a cleanup script, an accident) turns a verified
run into an unverified one without a refusal. The manifest says so in `source_integrity.status`, but a user who does not
read it will not notice. A corrupt file and an absent file are also reported the same way.
**Fix:** distinguish `record_missing` from `record_unreadable`; for runs created by this server version (an upload log or
`00_source` timestamp newer than 0.9.3) refuse unless the request carries an explicit `accept_unverified: true`; show the
state in the page header next to the run id.
**Test:** delete the record, assert the job is refused; legacy runs without a record still run, flagged.
- [ ] Statuses. [ ] Refusal and override. [ ] UI badge. [ ] Tests.

### N-08 (P2 [C]): Several routes use the source without re-verifying it
**Where:** `api_reimport_range`, `api_reanalyze_roi` (preview decode, pre-analysis numbers), `api_export_window_video`.
Only `execute_job` calls `check_source_integrity`. The window-export record copies `integrity.get("sha256")` from the
upload record; it never hashes the file it actually read.
**Problem:** a clip exported or analysed after the source changed on disk carries the upload hash as if it were
verified. The ROI and previews an examiner relies on can also come from a damaged file.
**Fix:** call `check_source_integrity` in the three routes (a 2 GB hash is a few seconds; cache by size and mtime only
as an optimisation, never as the recorded value) and write `source_sha256_at_export` plus the status into the export
record; refuse on MISMATCH.
**Test:** corrupt a byte of `00_source`, assert 409 on each route.
- [ ] Add checks. [ ] Record fields. [ ] Tests.

### N-09 (P2 [C]): Deleting a run can half-fail
**Where:** `_remove_run_dir_if_idle`. It renames the run to `.deleting-<id>-<rand>`, sizes it, **logs the deletion**, then
calls `shutil.rmtree(trash)` with no handler.
**Problem:** if `rmtree` raises (permissions, a busy memmap, an Android storage quirk), the API returns 500, the run is
already invisible (the name no longer matches `RUN_ID_RE`), `deletions.log` says it was deleted, the space is not freed,
the quota does not count it, and nothing removes the leftover on the next start. Evidence can sit half-deleted and
unlisted.
**Fix:** wrap `rmtree`, log `delete_failed` with the error and leave the directory named so a retry is possible; sweep
`.deleting-*` at startup (finish or report them); include them in `_runs_usage_bytes`; log the outcome, not the intent.
**Test:** monkeypatch `shutil.rmtree` to raise once; assert the log, the response, the leftover and the startup sweep.
- [ ] Error handling. [ ] Startup sweep. [ ] Usage accounting. [ ] Test.

### N-10 (P2 [C], design decision): The bundle proves consistency, not origin
**Where:** `_write_bundle`, `VERIFY_BUNDLE_PY`, `BUNDLE_LAYOUT`.
**State of the art here is good:** every file is hashed while copied and compared with the manifest, tampering returns 409,
and `verify_bundle.py` re-checks everything offline with the standard library. The code itself states the limit: a
tampered bundle can carry a tampered verifier and a rewritten `manifest.sha256`.
**Gap:** nothing anchors the manifest hash outside the ZIP. Someone who can rewrite the whole archive can make it
verify.
**Options (decide, do not guess):** show the manifest SHA-256 prominently in the page and in the field report so the
examiner writes it in their notes or case system; print it in the server log at seal time; optionally add a detached
signature (HMAC with a key held by the operator, or an ed25519 key pair) written beside the run, verified by
`verify_bundle.py --key`. Record the choice in the manifest (`seal: none|hmac|ed25519`).
- [ ] Decide. [ ] Show hash in UI, report and log. [ ] Optional signature. [ ] Test.

### N-11 (P3 [C]): `/api/health` is expensive and incomplete
`probe_hardware()` runs on every health call and, with torch installed (it is here), imports torch and queries CUDA:
about 2.8 s on a cold first call, in a request thread. The page calls health on open and on Import. It reports no disk
figures (see N-04).
**Fix:** cache the static part (module availability, GPU name) at startup; keep memory and free VRAM live; add disk.
- [ ] Cache. [ ] Add disk fields. [ ] Test.

### N-12 (P3 [C]): B6 with B5 breaks the streaming rule
`execute_job` builds `b6_ref_frames = [b6_ref_frames[i] for i in b5_sampled_idx ...]`. For a `FrameStore` that reads
each selected frame into a Python list (full-resolution uint8 each). B5 is exploratory and subsampled, so the cost is
bounded, but it is the one place where the job holds a clip in RAM.
**Fix:** a small index-view wrapper over the store (`__getitem__`, `__len__`) instead of a list.
- [ ] Wrapper. [ ] Test equal output.

### N-13 (P3 [C]): Documentation drift
- `CLAUDE.md` says `index.html` is about 7.1k lines and `MirrorLab.py` about 5.7k; they are 12.3k and 8.9k.
- The 2026-12-14 plan's status column is still all `[ ]` (G-16).
- `tests/README.md` is correct for Android now; the CLAUDE.md test commands do not mention `-p no:cacheprovider` vs the
  README's form. Keep one source.
- `CLAUDE.md` should list `--insecure-no-token` and `--quota-action` (G-06 checklist item).
- [ ] Update numbers and flag list. [ ] Plan status column.

### N-14 (P2 [C]): Poll loop abandons too early
Covered in N-02 part 1; listed separately so it is not lost if the rest of N-02 is deferred: raise `maxRetries` and the
back-off ceiling, and stop treating a `TypeError` from `fetch` (server unreachable) the same as an HTTP 5xx.
- [ ] Implement with N-02.

## 5. Ordered work plan

1. **Protect the work:** N-03 (commit after the section 7 checklist).
2. **Never lose or strand a run:** N-02 and N-14 (a long job is the normal case in the field), then N-04.
3. **Reproducibility:** N-01. An examiner will re-run; the bytes must match, or the manifest must say why not.
4. **Provenance holes:** N-07, N-08, N-06, then N-10 once you decide how the manifest hash is anchored.
5. **Deletion and quota safety:** N-09, N-05.
6. **Small clean-ups:** N-11, N-12, N-13.
7. Then the carry-over list below.

## 6. Carried over and still open (from the 2026-12-19 notes and the 2026-12-16 audit)

- Decision for you: `b1_lambda` default (changes forensic results, so it was not touched).
- Browser engine with thousands of frames in one tab needs compressed or OPFS-backed storage (not started).
- Browser engine holds source frames twice (page and worker, about 2 MB per frame at 960 px).
- Tab memory with results open in Python mode: 585 MB at 500 frames of 1080p; the 400 MB target is not met because the
  preview frames (about 350 MB) stay resident.
- Never exercised: WebGPU self-test, live capture, a touch device, real footage, RAFT / Retinexformer / WindowSeat.
- G-17: verification pass over T15, T19, T20 and T22 to T39.
- "Complete and correct" still needs what section 6 of the previous audit lists: real-footage validation of B8 and B9,
  Android Chrome run-through, and a known-answer end-to-end test sealed and verified by an independent tool.

## 7. Verification checklist for every change

```
python -m py_compile MirrorLab.py
# extract the page script, then: node --check page.js
node --test --test-timeout=300000 tests/js/
OPENBLAS_CORETYPE=ARMV8 /usr/bin/python -m pytest tests -q -p no:cacheprovider
sh tailwind/rebuild.sh        # after adding utility classes
```
Run the determinism check (`determinism.py` pattern: same job twice, compare `sha256` / `video_sha256`) after any change to
a branch, the frame scheduler or the encoder. Update `CHANGELOG.md` for every change and keep `APP_VERSION` in sync.
Do not run the full suites while a user job is active on the same device (it competes for RAM and CPU).

## 8. Work log, 2026-12-20 (unattended session)

Done, with the tests that guard each item:

| Item | Change | Tests |
|---|---|---|
| N-01 | `restore()` in `run_b4_multiframe_sr`: the GPU gets frames with `index % 5` in `{0, 2}`; the artifact records `reproducible` and `gpu_assignment` | `tests/test_b4_reproducible.py`; experiment: four GPU runs now give one B4 hash (GPU 20 / CPU 28 every time) |
| N-02, N-14 | Poll survives a 10-minute outage; Cancel stays until a terminal state; job id kept in `localStorage`; `GET /api/jobs?active=1`; `resumeServerJobs` / `watchRemoteJob` | `tests/js/job_follow.test.mjs`, `tests/test_hardening_n.py::test_active_jobs_listing`; **headless Chromium**: a page opened during a running job found it, showed Cancel, and Cancel stopped it |
| N-04 | `_disk_refusal`, `disk_free_bytes`, ENOSPC handling, `/api/health` disk fields, `MIRRORLAB_DISK_RESERVE_GB` | `test_hardening_n.py` (4 tests) |
| N-05 | `_enforce_runs_disk_quota` refuses before deleting when pruning cannot succeed | 2 tests |
| N-06 | `PARAM_RANGES`, `PARAM_CHOICES`, `PARAM_INTEGER_KEYS`; every page control checked against its own min/max | 18 refusals plus "everything the page sends is accepted" |
| N-07 | `RECORD_DAMAGED` refuses; `record_missing` runs with a warning in the manifest | 2 tests |
| N-08 | `verify_source_for_route` on re-import, ROI re-analysis, export (export re-hashes and records `source_sha256_at_export`) | 4 tests |
| N-09 | `rmtree` failure logged `_FAILED`, `_sweep_deleting_dirs` at start, quota counts `.deleting-*` | 1 test |
| N-10 (part) | `manifest_sha256` in the job log, the job status and the page log | 1 test; seen in the page log in headless Chromium |
| N-11 | probe warmed in a thread at start; `disk_free_gb` in health | 1 test |
| N-12 | `IndexedFrames` replaces the list in the B5/B6 path | 1 test |
| N-13 | `CLAUDE.md` numbers, flags and new rules; `CHANGELOG.md` | none needed |
| N-15 | `httpErrorText` for run submission, ROI re-scan and window export | `job_follow.test.mjs` |

Final runs: `pytest tests` 336 passed; `node --test tests/js/` 310 of 310; page script parses; a full Python-mode run in headless
Chromium (upload, import, 17 artifacts, manifest hash line, no console errors, Cancel hidden afterwards).

**Not done, and why**
- N-03: committed locally on `audit-fixes` in three commits (backend, page, docs) at your later request to continue; **not pushed**, so there is still no off-device copy.
- N-10: done as an HMAC seal with an operator-held key (a symmetric key, so the verifier needs the same secret). If you need a signature that third parties can check without the secret, that would be ed25519 and a public-key distribution decision, which is still open.
- N-16: one unexplained difference in a B1 video on a first run; 18 later runs matched. Nothing time-dependent was found in B1; re-check if it recurs.
- N-13: the 2026-12-14 plan's status column is still all `[ ]`.
- Everything in section 6 (real footage, WebGPU, touch device, model branches, `b1_lambda` decision) is unchanged.
- The browser engine (CV worker) was not changed; N-06 range checks apply to the Python API only, the page's sliders already bound the browser engine.
