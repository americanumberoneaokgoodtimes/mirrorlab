import test from 'node:test';
import assert from 'node:assert/strict';
import { loadPage } from './harness.mjs';

const fakeEl = () => ({
  textContent: '', value: '', disabled: false, style: {}, width: 4, height: 4,
  classList: { add() {}, remove() {}, toggle() {} },
  getContext() { return { clearRect() {} }; },
});

function page(...names) {
  const ctx = loadPage(...names);
  const els = {};
  const calls = { toasts: [], populate: 0, uploads: 0 };
  Object.assign(ctx, {
    $: (id) => (els[id] ??= fakeEl()),
    _imgCache: new Map(),
    stageCanvas: { width: 4, height: 4 },
    stageCtx: { clearRect() {} },
    closeImportRangeModal() {}, renderDecodeWarning() {}, syncRemoteRunButtons() {}, syncReimportButton() {},
    syncTrimControlsToFrames() {}, addLog() {}, updateWindowSeatGate() {}, resetDeleteConfirmState() {},
    populateResultsTab() { calls.populate++; },
    showToast(msg, kind) { calls.toasts.push([msg, kind]); },
    getApiUrl: () => 'http://x',
    getApiHeaders: () => ({}),
    state: { uploadGeneration: 0, artifacts: [], frames: [], engineMode: 'python' },
  });
  ctx.calls = calls;
  return ctx;
}

// T1.9
test('resetUploadState terminates the ghost pre-analysis worker and invalidates its sequence', () => {
  const ctx = page('resetUploadState', 'clearArtifactsAndRevokeUrls', 'revokeArtifactUrls');
  let terminated = 0;
  ctx.state.ghostPreWorker = { terminate() { terminated++; } };
  ctx.state.ghostPreSeq = 5;
  ctx.resetUploadState();
  assert.equal(terminated, 1);
  assert.equal(ctx.state.ghostPreWorker, null);
  assert.equal(ctx.state.ghostPreSeq, 6);
});

test('deleting the remote run clears artifacts, manifest and the results tab', async () => {
  const ctx = page('handleDeleteRemoteRun', 'deleteRemoteRunById', 'clearArtifactsAndRevokeUrls', 'revokeArtifactUrls');
  ctx.fetch = async () => ({ ok: true, text: async () => '' });
  Object.assign(ctx.state, {
    pythonRunId: 'run-1', deleteConfirmPending: true,
    artifacts: [{ id: 'a', url: '/api/runs/run-1/x.png' }], manifest: { job_id: 'j' },
  });
  await ctx.handleDeleteRemoteRun();
  assert.equal(ctx.state.pythonRunId, null);
  assert.equal(ctx.state.artifacts.length, 0);
  assert.equal(ctx.state.manifest, null);
  assert.ok(ctx.calls.populate >= 1);
});

// T1.10
function loupePage(bannerL, bannerR, offL, offR) {
  const ctx = page('renderCompareLoupe');
  const sample = (off) => ({ getContext: () => ({ getImageData: (x, y) => { off.hit = [x, y]; return { data: [10, 20, 30, 255] }; } }), width: off.w, height: off.h });
  const L = sample(offL), R = sample(offR);
  const lCanvas = { width: 96, height: 96, getContext: () => ({ fillRect() {}, drawImage() {}, strokeRect() {} }) };
  const els = {};
  ctx.$ = (id) => (id === 'compare-loupe-canvas' ? lCanvas : (els[id] ??= fakeEl()));
  Object.assign(ctx, {
    _offL: L, _offR: R,
    compareCanvas: { width: 100, height: 100 + Math.max(bannerL, bannerR) },
  });
  Object.assign(ctx.state, {
    loupeEnabled: true, comparePointer: [50, 0], artifacts: [{ bannerH: bannerL }, { bannerH: bannerR }],
    compareLeftIdx: 0, compareRightIdx: 1,
  });
  ctx.els = els;
  return ctx;
}

test('compare loupe samples the same body pixel in both panes when only one has a banner', () => {
  const offL = { w: 100, h: 100 }, offR = { w: 100, h: 128 };
  const ctx = loupePage(0, 28, offL, offR);
  ctx.state.comparePointer = [50, 28 + 50]; // middle of the shared body
  ctx.renderCompareLoupe();
  assert.deepEqual(offL.hit, [50, 50]);
  assert.deepEqual(offR.hit, [50, 28 + 50]);
});

test('compare loupe reports BANNER instead of sampling inside the banner strip', () => {
  const offL = { w: 100, h: 100 }, offR = { w: 100, h: 128 };
  const ctx = loupePage(0, 28, offL, offR);
  ctx.state.comparePointer = [50, 10];
  ctx.renderCompareLoupe();
  assert.equal(offL.hit, undefined);
  assert.match(ctx.els['compare-loupe-left'].textContent, /BANNER/);
});

// T1.5
test('result videos decode lazily and at most three stay decoded', async () => {
  const ctx = page('ensureArtifactFrames', 'touchDecodedArtifact', 'MAX_DECODED_VIDEOS', '_decodedLru', 'makeFrameReel', 'decodeFrameBlob', 'REEL_CACHE_FRAMES', 'serverFrameReel');
  let decodes = 0;
  Object.assign(ctx, {
    getBrowserRamBudget: () => ({ bytes: 1e12, detail: 'test' }),
    fmtBytes: String,
    decodeHtml5VideoFramesRange: async () => { decodes++; return { frames: [{}, {}], summary: { complete: true } }; },
  });
  const mk = (id) => ({ id, title: id, branch: id, videoFrames: null,
    lazyVideo: { url: 'u', blob: {}, maxW: 640, decodeLimit: 10, importAll: false, outputFps: 15, loading: null } });
  const arts = ['a', 'b', 'c', 'd', 'e'].map(mk);
  Object.assign(ctx.state, { artifacts: arts, compareLeftIdx: 0, compareRightIdx: 1 });
  for (const a of arts) await ctx.ensureArtifactFrames(a);
  assert.equal(decodes, 5);
  const decoded = arts.filter((a) => a.videoFrames);
  assert.equal(decoded.length, 3);
  assert.ok(arts[0].videoFrames && arts[1].videoFrames, 'the two selected panes are never evicted');
  await ctx.ensureArtifactFrames(arts[0]);
  assert.equal(decodes, 5, 'already decoded: no second decode');
});

test('a video over the tab RAM budget is refused with a reason, not decoded', async () => {
  const ctx = page('ensureArtifactFrames', 'touchDecodedArtifact', 'MAX_DECODED_VIDEOS', '_decodedLru', 'makeFrameReel', 'decodeFrameBlob', 'REEL_CACHE_FRAMES', 'serverFrameReel');
  let decodes = 0;
  Object.assign(ctx, {
    getBrowserRamBudget: () => ({ bytes: 1000, detail: 'tiny' }),
    fmtBytes: String,
    decodeHtml5VideoFramesRange: async () => { decodes++; return { frames: [], summary: { complete: true } }; },
  });
  const art = { id: 'x', title: 'X', videoFrames: null, lazyVideo: { url: 'u', blob: {}, maxW: 640, decodeLimit: 100, loading: null } };
  await assert.rejects(ctx.ensureArtifactFrames(art), /tab budget/);
  assert.equal(decodes, 0);
  assert.equal(art.lazyVideo.loading, null);
});

// T2.10
function profilePage() {
  const ctx = page('importSessionProfile', 'isQuadConvexAndValid');
  const els = {};
  const slider = (min, max, step) => ({ ...fakeEl(), min: String(min), max: String(max), step: String(step), value: '' });
  const defs = {
    'param-b1-lambda': slider(0.5, 4, 0.1), 'param-b2-gain': slider(1, 8, 0.5),
    'param-b8-dx': slider(-24, 24, 1), 'chk-b1-all-frames': { ...fakeEl(), checked: false },
    'param-b1-frames': slider(8, 120, 1), 'param-frame-step': slider(1, 30, 1), 'param-b1-step': slider(1, 30, 1),
  };
  Object.assign(els, defs);
  ctx.$ = (id) => (els[id] ??= { ...fakeEl(), min: '', max: '', step: '', checked: false });
  Object.assign(ctx, { updateSamplingSummaryUi() {}, renderStageFrame() {}, runBrowserPreAnalysis() {} });
  Object.assign(ctx.state, { width: 100, height: 80, engineMode: 'python', roiQuad: [[1, 1], [50, 1], [50, 50], [1, 50]] });
  ctx.els = els;
  return ctx;
}
const profileFile = (obj) => ({ name: 'p.json', text: async () => JSON.stringify(obj) });

test('a session profile with NaN, a crossed quad and an out-of-range slider is clamped or rejected', async () => {
  const ctx = profilePage();
  const before = JSON.stringify(ctx.state.roiQuad);
  await ctx.importSessionProfile(profileFile({
    roi_quad_norm: [[0.1, 0.1], [0.9, 0.9], [0.9, 0.1], [0.1, 0.9]], // bow-tie
    params: { b1_lambda: 999, b2_gain: null, b8_dx: -500, frame_step: 7.4 },
  }));
  assert.equal(JSON.stringify(ctx.state.roiQuad), before, 'crossed quad rejected');
  assert.ok(ctx.calls.toasts.some(([m]) => /ROI rejected/.test(m)));
  assert.equal(ctx.els['param-b1-lambda'].value, '4');
  assert.equal(ctx.els['param-b8-dx'].value, '-24');
  assert.equal(ctx.els['param-b2-gain'].value, '', 'null is not applied');
  assert.equal(ctx.els['param-frame-step'].value, '7');
});

test('a valid profile quad is applied', async () => {
  const ctx = profilePage();
  await ctx.importSessionProfile(profileFile({ roi_quad_norm: [[0.1, 0.1], [0.9, 0.1], [0.9, 0.9], [0.1, 0.9]] }));
  assert.equal(ctx.state.roiQuad.length, 4);
  assert.deepEqual(JSON.parse(JSON.stringify(ctx.state.roiQuad[2])), [Math.round(0.9 * 100), Math.round(0.9 * 80)]);
});

test('a profile choice that is not an option of its control is refused and named, a valid one is applied', async () => {
  const ctx = profilePage();
  const select = (values, value) => ({ ...fakeEl(), options: values.map((v) => ({ value: v })), value });
  ctx.els['param-sampling-mode'] = select(['step', 'autofit'], 'step');
  ctx.els['param-b7-mode'] = select(['dstretch', 'rb_skew'], 'dstretch');
  ctx.els['param-b10-band'] = select(['low', 'mid', 'high'], 'mid');
  await ctx.importSessionProfile(profileFile({ params: { sampling_mode: 'every_other', b7_mode: 'rb_skew', b10_band: 'ultra' } }));
  assert.equal(ctx.els['param-sampling-mode'].value, 'step', 'an unknown mode leaves the control as it was');
  assert.equal(ctx.els['param-b10-band'].value, 'mid');
  assert.equal(ctx.els['param-b7-mode'].value, 'rb_skew', 'a valid choice is applied');
  const toast = ctx.calls.toasts.map(([m]) => m).find((m) => /ignored/.test(m));
  assert.ok(toast && /sampling_mode = "every_other"/.test(toast) && /b10_band = "ultra"/.test(toast) && !/b7_mode/.test(toast), toast);
});

// T2.2
test('backendTrimRange sends exact source-frame indices when the previews carry them', () => {
  const ctx = page('backendTrimRange');
  Object.assign(ctx.state, {
    frames: [{}, {}, {}, {}], frameIndices: [100, 130, 160, 200], frameTimes: [3.336, 4.338, 5.339, 6.673], totalDurationSec: 7,
  });
  assert.deepEqual(JSON.parse(JSON.stringify(ctx.backendTrimRange(0, 3))), { start_frame: 100, end_frame: 200 });
  assert.deepEqual(JSON.parse(JSON.stringify(ctx.backendTrimRange(1, 2))), { start_frame: 130, end_frame: 160 });
});

test('backendTrimRange falls back to seconds when indices are missing or misaligned', () => {
  const ctx = page('backendTrimRange');
  Object.assign(ctx.state, { frames: [{}, {}], frameIndices: null, frameTimes: [1.2344, 2.5], totalDurationSec: 3 });
  assert.deepEqual(JSON.parse(JSON.stringify(ctx.backendTrimRange(0, 1))), { start_sec: 1.234, end_sec: 2.5 });
  ctx.state.frameIndices = [5];
  assert.ok('start_sec' in ctx.backendTrimRange(0, 1));
});

// T1.11
test('pinging the API never uploads a loaded file by itself', async () => {
  const ctx = page('pingPythonApi', 'resumeServerJobs', 'watchRemoteJob', 'recalledActiveJob', 'forgetActiveJob', 'ACTIVE_JOB_KEY', 'OFFLINE_LIMIT_MS');
  ctx.fetch = async () => ({
    ok: true,
    json: async () => ({ version: 'x', hardware: { gpu_name: 'cpu', free_vram_gb: 0 } }),
  });
  ctx.uploadAndAnalyzeOnPythonBackend = async () => { ctx.calls.uploads++; return true; };
  Object.assign(ctx.state, { uploadedFile: { name: 'a.avi' }, pythonRunId: null });
  const ok = await ctx.pingPythonApi();
  assert.equal(ok, true);
  assert.equal(ctx.calls.uploads, 0);
  assert.ok(ctx.calls.toasts.some(([m]) => /Re-Import Range/.test(m)));
});

test('a second upload for the same source is refused while one is in flight', async () => {
  const ctx = page('uploadAndAnalyzeOnPythonBackend');
  let release;
  let started = 0;
  ctx.uploadAndAnalyzeOnPythonBackendInner = () => { started++; return new Promise((r) => { release = r; }); };
  const first = ctx.uploadAndAnalyzeOnPythonBackend({ name: 'a' });
  const second = await ctx.uploadAndAnalyzeOnPythonBackend({ name: 'a' });
  assert.equal(second, false);
  assert.equal(started, 1);
  release(true);
  assert.equal(await first, true);
  assert.equal(ctx.state.uploadingInFlight, null);
});
