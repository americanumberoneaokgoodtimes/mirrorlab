# MirrorLab Functionality & UI Audit

- **Date:** 2026-12-26
- **Auditor:** Antigravity
- **Target:** `MirrorLab` v0.9.3 ([index.html](file:///home/kali/home/git/mirrorlab/index.html), [MirrorLab.py](file:///home/kali/home/git/mirrorlab/MirrorLab.py))
- **Baseline Test Suite:**
  - Python (`pytest`): **373 passed** (`OPENBLAS_CORETYPE=ARMV8 /usr/bin/python -m pytest tests -q -p no:cacheprovider`)
  - JavaScript (`node:test`): **345 passed** (`node --test --test-timeout=300000 tests/js/`)

---

## 1. Executive Summary

MirrorLab's core forensic pipeline (dual Browser/Python engines, B1–B12 optical/temporal/spectral branches, SWGDE SHA-256 provenance manifests, frame-reel comparator, ROI homography, and source integrity checks) is technically mature and well-tested. Earlier audits (`G-`, `N-`, `R-`) resolved major forensic validity, memory-streaming, and security issues.

However, a full review of the user interface and end-to-end examiner workflows reveals several **UI flaws, discoverability gaps, and missing quality-of-life features** that slow down real forensic investigations or risk operator mistakes:

1. **Comparator asymmetry & missing active state:** No Swap A ↔ B button, no visual indicator on artifact cards showing which streams are loaded in Left (A) vs. Right (B), and no way to assign Left (A) directly from the artifact gallery.
2. **Silent Preview Mode hazard:** Toggling `Preview (fast, NON-FORENSIC)` gives no live visual feedback on the Run button or on the branches/settings it skips (`B4`/`B5` in browser mode; `analysis_res`/`b1_subpixel` in Python mode).
3. **Raw-only Manifest & Log inspection:** Examiners must scroll raw JSON in Tab 3 to verify `source_integrity`, `mode`, `case`, `warnings`, `branch_errors`, and `manifest_sha256`, and `#log-viewer` lacks Clear and Warn/Error filtering.
4. **Historic Viewer gaps:** Tab 5 cannot delete stored runs (forcing a trip to Tab 4), and `/api/runs` omits `case` (`case_id`, `examiner`) and `mode` (`forensic` / `preview`) from run listings, preventing search/triage by case number.
5. **Preset persistence & B12 omission:** Clicking `Core`, `Optics Lab`, or `All Forensic` does not persist to `localStorage`, and `B12 · IR / Channel Isolation` is left out of `Optics Lab`.
6. **Input & comparator ergonomics:** API token field has no show/hide toggle; wipe mode has no double-click reset to 50%; keyboard shortcuts (`1–5` tabs, `W`/`Q`/`O` comparator modes, `?` help modal) are missing or undiscoverable.
7. **Backend health observability:** `/api/health` omits `max_concurrent_jobs` and `max_runs_gb`.

---

## 2. Detailed Findings

### UI-01 · Comparator lacks Swap A ↔ B, Left-Pane Card Assignment, and Active Badges (High)
- **Location:** [index.html](file:///home/kali/home/git/mirrorlab/index.html#L791-L806), `populateResultsTab` ([index.html](file:///home/kali/home/git/mirrorlab/index.html#L9712-L9805)).
- **Observation:** Clicking any card in `#artifacts-grid` sets `state.compareRightIdx` (`B`). There is no button to swap Left (`A`) and Right (`B`), no way to set `A` from a card without using the `<select>` dropdown, and no visual `A` / `B` badge or border highlight on the gallery cards.
- **Impact:** Comparing two processed branches (e.g., `B1` vs `B3`, or `B8` vs `B11`) requires hunting through dropdowns, and it is easy to lose track of which cards are currently loaded.
- **Remediation:** Add a `⇄ Swap A/B` button next to the comparator dropdowns, add active `A` / `B` badges and highlight borders to `#artifacts-grid` cards, and add a `Set A` action button on each card.

### UI-02 · Preview Mode (`chk-preview`) Gives No Live Visual Feedback Before Running (High)
- **Location:** [index.html](file:///home/kali/home/git/mirrorlab/index.html#L187-L191), `#btn-run-pipeline` ([index.html](file:///home/kali/home/git/mirrorlab/index.html#L548-L550)), `syncEngineOnlyControls` ([index.html](file:///home/kali/home/git/mirrorlab/index.html#L12169-L12180)).
- **Observation:** `chk-preview` is only read when `collectSelectedBranchesAndParams()` runs. Checking it does not update `#btn-run-pipeline`, does not visually mark `B4` / `B5` as skipped in browser mode, and does not indicate that `analysis_res` / `b1_subpixel` are overridden in Python mode.
- **Impact:** Examiners can accidentally run a non-forensic preview job (which cannot be exported as an evidence bundle or forensic report) or wonder why B4/B5 produced no output.
- **Remediation:** Add `syncPreviewModeUi()` bound to `chk-preview` and engine switches: change `#btn-run-pipeline` label/styling to `Run Preview (Non-Forensic)` when active, and visually dim/annotate skipped branch cards/controls.

### UI-03 · Manifest Tab Lacks a Forensic Summary Strip and Log Filtering (High)
- **Location:** [index.html](file:///home/kali/home/git/mirrorlab/index.html#L953-L990).
- **Observation:** Tab 3 displays only two raw scrolling boxes (`#log-viewer` and `#manifest-preview`). Verifying `source_integrity.status`, `mode`, `case`, `warnings`, `branch_errors`, `branch_skips`, or copying `manifest_sha256` requires reading raw JSON. `#log-viewer` also has no Clear or Warn/Error filter controls.
- **Impact:** Slows down post-run verification and increases the chance of overlooking a `branch_errors` entry or `unverified` source integrity state.
- **Remediation:** Add a compact **Forensic Summary Strip** above the raw log/JSON panes (Mode, Source Integrity badge, Case/Examiner, Artifact count, Warnings/Errors/Skips count, and `manifest_sha256` with Copy) plus **Clear** and **Warn/Error Only** controls on `#log-viewer`.

### UI-04 · Historic Viewer Missing Run Deletion & Case/Mode Metadata (Medium)
- **Location:** [index.html](file:///home/kali/home/git/mirrorlab/index.html#L12611-L12650); [MirrorLab.py](file:///home/kali/home/git/mirrorlab/MirrorLab.py#L9202-L9233) (`api_list_runs`).
- **Observation:** Tab 5 (`Historic Viewer`) lists stored runs with `Open in workbench` and `Bundle ↓`, but has no `Delete` action (unlike Tab 4's Workspace Manager). Meanwhile, `GET /api/runs` does not surface `case` (`case_id`, `examiner`) or `mode` (`forensic`/`preview`) from `manifest.json`.
- **Impact:** Examiners managing multiple cases cannot search by case number or distinguish preview runs from forensic runs in Historic Viewer, and must switch tabs to delete a run.
- **Remediation:** Update `api_list_runs` in `MirrorLab.py` to include lightweight `mode`, `case_id`, and `examiner` fields from `manifest.json` when available; display them as badges in Historic Viewer, include them in `#hv-filter` search, and add a two-click `Delete` button to `hvRunCard`.

### UI-05 · Branch Presets Do Not Persist & B12 Is Excluded from Optics Lab (Medium)
- **Location:** [index.html](file:///home/kali/home/git/mirrorlab/index.html#L12832-L12855).
- **Observation:** `applyBranchPreset` updates `chk-b1..chk-b12` but does not call `saveUserSettings()`, so preset selections are lost on page reload. Additionally, `Optics Lab (B7–B11)` omits `B12` (`chk-b12`, IR / Channel Isolation).
- **Remediation:** Persist preset changes via `saveUserSettings()`, include `chk-b12` in Optics Lab (`Optics Lab (B7–B12)`), and add a `B1 Only` quick reset button.

### UI-06 · API Token Reveal Toggle & Wipe 50% Double-Click Reset (Medium)
- **Location:** [index.html](file:///home/kali/home/git/mirrorlab/index.html#L146), `#compare-canvas` pointer handlers.
- **Observation:** `#api-token-input` is `type="password"` with no visibility toggle; `#compare-canvas` has no quick reset to 50% wipe.
- **Remediation:** Add an eye/reveal toggle button for `#api-token-input` and double-click on `#compare-canvas` in wipe mode to reset `wipeRatio = 0.5`.

### UI-07 · Keyboard Navigation & Shortcuts Help Modal (Medium)
- **Location:** [index.html](file:///home/kali/home/git/mirrorlab/index.html#L13006-L13050).
- **Observation:** Useful shortcuts (`Space`, `←/→`, `I/O`, `Z`, `B`, `Esc`) exist, but there is no `?` shortcuts reference modal, no `1`–`5` tab switching, and no comparator mode shortcuts (`W` Wipe, `Q` Quad, `O` Overlay).
- **Remediation:** Add `1`–`5` tab switching, `W`/`Q`/`O` comparator mode shortcuts on Tab 2, and a `?` button + modal listing all keyboard shortcuts.

### FUNC-01 · `/api/health` Missing Concurrency & Quota Metadata (Low)
- **Location:** [MirrorLab.py](file:///home/kali/home/git/mirrorlab/MirrorLab.py#L8488-L8496).
- **Observation:** `/api/health` returns `version`, `hardware`, `disk_free_gb`, `disk_reserve_gb`, but omits `max_concurrent_jobs` and `max_runs_gb`.
- **Remediation:** Include `max_concurrent_jobs` and `max_runs_gb` in `/api/health`.

### ARCH-01 · Monolithic Single-File Structure (Observation)
- **Location:** [index.html](file:///home/kali/home/git/mirrorlab/index.html) (~13.3k lines), [MirrorLab.py](file:///home/kali/home/git/mirrorlab/MirrorLab.py) (~9.6k lines).
- **Observation:** Single-file deployment is an intentional requirement for offline `file://` usage and single-script `uv run` execution (per `CLAUDE.md`). Future refactoring could split backend helpers into a sibling package or keep clean modular section boundaries while preserving the single-file entrypoints. All new code in Task 2 is structured as small, self-contained helper functions.

---

## 3. Task 2 Remediation Plan

1. **Backend (`MirrorLab.py`):**
   - Enrich `/api/runs` entries with `mode`, `case_id`, `examiner` (safely read from `manifest.json` when present).
   - Enrich `/api/health` with `max_concurrent_jobs` and `max_runs_gb`.
2. **Frontend (`index.html`):**
   - Comparator: `⇄ Swap A/B` button, `Set A` button + `A`/`B` active badges on gallery cards, double-click wipe reset.
   - Preview Mode: live `syncPreviewModeUi()` feedback on `#btn-run-pipeline` and skipped branch/control indicators.
   - Manifest & Logs: Forensic Summary Strip (`#manifest-summary-strip`) + Log `Clear` and `Warn/Error` filter.
   - Historic Viewer: Case/Mode badges, filter integration, and two-click `Delete` button.
   - Presets & Header: Persist presets (`saveUserSettings()`), include `B12` in Optics Lab, add `B1 Only`, API token reveal toggle, `?` Keyboard Shortcuts modal, and `1–5`/`W`/`Q`/`O` shortcuts.
3. **Verification:**
   - Rebuild inlined Tailwind CSS (`sh tailwind/rebuild.sh`).
   - Add unit tests for new backend and frontend behaviors.
   - Re-run full `pytest` and `node:test` suites and update `CHANGELOG.md`.
