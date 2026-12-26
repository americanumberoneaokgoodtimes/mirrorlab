// A run's results and manifest belong to the source that was loaded when it started.
import test from 'node:test';
import assert from 'node:assert/strict';
import { loadPage } from './harness.mjs';

const SHA_A = 'a'.repeat(64);
const SHA_B = 'b'.repeat(64);

const fakeEl = () => ({
  textContent: '', value: '', disabled: false, checked: false, style: {}, width: 4, height: 4, href: '', download: '',
  classList: { add() {}, remove() {}, toggle() {} },
  getContext: () => ({ clearRect() {} }),
  click() {},
});

const deferred = () => {
  let resolve, reject;
  const promise = new Promise((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
};
const flush = () => new Promise((r) => setImmediate(r));

const frame = () => ({ width: 4, height: 4, data: new Uint8ClampedArray(64) });
const oldArtifact = () => ({ id: 'old', dataUrl: 'blob:old', isObjectUrl: true, videoFrames: null });

// Page context holding the run code, with stubbed CV/DOM helpers. A source is loaded and has old results.
function page(...names) {
  const ctx = loadPage('resetUploadState', 'clearArtifactsAndRevokeUrls', 'revokeArtifactUrls',
    'snapshotSource', 'rehashSource', 'sourceIntegrityRecord', 'countVideoOutputs', 'estimateRunBytes', 'maxRunFramesWithin', 'STREAM_MIN_FRAMES', 'STREAM_FIXED_BYTES_PER_PIXEL', 'sourceFpsProvenance', 'isImageSource', 'assertSameSource', 'setRunActive', 'httpErrorText', 'rememberActiveJob', 'forgetActiveJob', 'recalledActiveJob', 'cancelRemoteJob', 'ACTIVE_JOB_KEY', 'OFFLINE_LIMIT_MS',
    'publishRunResults', 'backendTrimRange', 'readCaseFields', 'MANIFEST_SCHEMA', 'MANIFEST_COMMON_KEYS',
    'B1_BEZEL_RING_PX', 'B1_ANCHOR_MIN_TEXTURE', 'resolveB1Anchor', 'anchorTexture', 'buildAnchorMaskUint8', ...names);
  const els = {};
  const revoked = [];
  const shown = [];
  Object.assign(ctx, {
    computeSha256OfFileStreaming: async () => SHA_A,  // the file on disk still matches the hash taken at load
    URL: { revokeObjectURL: (u) => revoked.push(u), createObjectURL: () => 'blob:new' },
    $: (id) => (els[id] ??= fakeEl()),
    _imgCache: new Map(),
    stageCanvas: { width: 4, height: 4 },
    stageCtx: { clearRect() {} },
    closeImportRangeModal() {}, renderDecodeWarning() {}, syncRemoteRunButtons() {}, syncReimportButton() {},
    syncTrimControlsToFrames() {}, populateResultsTab() {}, switchTab() {}, addLog() {}, setProgress() {},
    showToast: (msg) => shown.push(msg),
    formatSec: (s) => `${s}s`,
    els, revoked, shown,
    state: {
      uploadGeneration: 0, engineMode: 'browser', sourceMode: 'upload',
      uploadedFile: { name: 'a.avi', type: 'video/avi' }, uploadedSha: SHA_A,
      uploadedProbe: { detectedFps: 25, fpsSource: 'container' },
      frames: [frame(), frame()], frameTimes: [0, 0.04], fps: 25, width: 4, height: 4,
      nativeWidth: 4, nativeHeight: 4, trimStartIdx: 0, trimEndIdx: 1, totalDurationSec: 0.04,
      roiQuad: [[0, 0], [3, 0], [3, 3], [0, 3]], pythonRunId: null,
      artifacts: [oldArtifact()], manifest: { run_id: 'previous' }, exportLog: [],
    },
  });
  return ctx;
}

// runSelectedBranches on the browser engine; `worker` is the pending CV worker reply.
function browserRun(stateExtra = {}, overrides = {}) {
  const ctx = page('runSelectedBranches');
  Object.assign(ctx.state, stateExtra);
  const worker = deferred();
  Object.assign(ctx, {
    isQuadConvexAndValid: () => true,
    collectSelectedBranchesAndParams: () => ({ branches: ['B7_SPECTRAL_CHROMA'], params: { frame_step: 1 }, maskOutside: false }),
    orderQuadClockwise: (q) => q,
    computeRectifiedDimensions: () => [4, 4],
    describeAnalysisResolution: () => ({ analysis_size_px: [4, 4] }),
    readCaseFields: () => ({ case_id: null, examiner: null }),
    getRamBudget: () => ({ bytes: 1e9, detail: '' }),
    pickWorkerFrameIndices: () => ({ indices: [0, 1], effectiveStep: 1 }),
    roiCropBox: () => ({ x: 0, y: 0, w: 4, h: 4 }),
    fmtBytes: (n) => `${n}B`,
    RAM_WARN_FRACTION: 0.7,
    APP_VERSION: 'test', SHA256_HASH_IMPL: 'test-impl', subtleSha256State: { used: false },
    navigator: {},
    window: {},
    ImageData: class { constructor(data, w, h) { Object.assign(this, { data, width: w, height: h }); } },
    runCvPipelineInWorker: () => worker.promise,
    registerArtifact: async (id) => ({ id, dataUrl: `blob:${id}`, isObjectUrl: true, videoFrames: null }),
  });
  const reply = () => worker.resolve({
    T_n: 2, effectiveStep: 1,
    outputs: [{ id: 'b7', still: new ArrayBuffer(64), w: 4, h: 4, videoFrames: null }],
  });
  Object.assign(ctx, overrides);
  return { ctx, worker, reply, run: ctx.runSelectedBranches() };
}

test('a source snapshot does not follow later changes to the state', () => {
  const ctx = page();
  const snap = ctx.snapshotSource();
  Object.assign(ctx.state, {
    uploadedSha: SHA_B, uploadedFile: { name: 'b.avi' }, uploadedProbe: { detectedFps: 60 },
    sourceMode: 'synthetic', uploadGeneration: 9,
  });

  assert.deepEqual({ ...snap }, {
    sha256: SHA_A, fileName: 'a.avi', fps: 25, fpsOrigin: 'container', decode: null, capture: null, sourceMode: 'upload', generation: 0, file: { name: 'a.avi', type: 'video/avi' },
  });
});

test('the manifest describes the source and range the run started with', async () => {
  const { ctx, reply, run } = browserRun();
  await flush();
  Object.assign(ctx.state, {
    uploadedSha: SHA_B, uploadedFile: { name: 'b.avi' }, uploadedProbe: { detectedFps: 60, fpsSource: 'client_user' },
    fps: 60, frameTimes: [5, 6],
  });
  reply();
  await run;

  const m = ctx.state.manifest;
  assert.equal(m.source_sha256, SHA_A);
  assert.equal(m.source_file, 'a.avi');
  assert.equal(m.source_fps, 25);
  assert.equal(m.source_fps_origin, 'container');
  assert.equal(m.output_fps, 25);
  assert.equal(m.time_range_sec.end, 0.04);
  assert.equal(ctx.state.artifacts.map((a) => a.id).join(), 'b7');
  assert.deepEqual(ctx.revoked, ['blob:old']);
});

test('the manifest carries the import shortfall of the source the run started with', async () => {
  const { ctx, reply, run } = browserRun({
    sourceDecode: { planned_count: 10, missing_indices: [4], missing_count: 1, decode_complete: false, decode_warning: 'w' },
  });
  await flush();
  ctx.state.sourceDecode = null;
  reply();
  await run;
  assert.equal(ctx.state.manifest.source_decode.missing_count, 1);
  assert.deepEqual([...ctx.state.manifest.source_decode.missing_indices], [4]);
});

test('a run overtaken by a new source publishes nothing', async () => {
  const { ctx, reply, run } = browserRun();
  await flush();
  ctx.resetUploadState();
  reply();
  await run;

  assert.equal(ctx.state.manifest, null);
  assert.equal(ctx.state.artifacts.length, 0);
  assert.match(ctx.shown.join(), /discarded/);
});

test('a source change while artifacts are being registered discards them', async () => {
  const { ctx, reply, run } = browserRun();
  await flush();
  const register = ctx.registerArtifact;
  ctx.registerArtifact = async (id) => { ctx.resetUploadState(); return register(id); };
  reply();
  await run;

  assert.equal(ctx.state.manifest, null);
  assert.equal(ctx.state.artifacts.length, 0);
  assert.ok(ctx.revoked.includes('blob:b7'));
});

test('a failed run keeps the previous results and manifest', async () => {
  const { ctx, worker, run } = browserRun();
  await flush();
  worker.reject(new Error('boom'));
  await run;

  assert.equal(ctx.state.manifest.run_id, 'previous');
  assert.equal(ctx.state.artifacts.map((a) => a.id).join(), 'old');
  assert.deepEqual(ctx.revoked, []);
});

test('controls that load another source are disabled while a run is active', async () => {
  const { ctx, reply, run } = browserRun();
  await flush();
  const ids = ['btn-run-pipeline', 'file-upload-input', 'btn-load-demo', 'btn-recover-demo',
    'btn-reimport-range', 'sim-preset', 'sim-trans', 'sim-ghost', 'sim-parallax', 'sim-noise'];
  for (const id of ids) assert.equal(ctx.els[id]?.disabled, true, id);
  assert.equal(ctx.state.runActive, true);

  reply();
  await run;

  for (const id of ids) assert.equal(ctx.els[id].disabled, false, id);
  assert.equal(ctx.state.runActive, false);
});

for (const when of ['polling', 'asset download']) {
  test(`a Python-engine run overtaken during ${when} publishes nothing`, async () => {
    const ctx = page('runSelectedBranches', 'runPipelineOnPythonBackend', 'buildPythonRunArtifacts');
    const gate = deferred();
    const job = {
      status: 'completed', logs: [], manifest: {
        output_fps: 25, artifacts: [{ id: 'b7', url: '/x.png' }],
      },
    };
    Object.assign(ctx, {
      isQuadConvexAndValid: () => true,
      collectSelectedBranchesAndParams: () => ({ branches: ['B7_SPECTRAL_CHROMA'], params: { frame_step: 1 }, maskOutside: false }),
      orderQuadClockwise: (q) => q,
      scaleQuad: (q) => q,
      getApiUrl: () => '',
      getApiHeaders: () => ({}),
      sleepAbortable: async () => {},
      fetch: async (url) => {
        if (url.endsWith('/api/run')) return { ok: true, json: async () => ({ job_id: 'j1' }) };
        if (when === 'polling') await gate.promise;
        return { ok: true, json: async () => job };
      },
      fetchProtectedAssetBlobUrl: async () => {
        if (when === 'asset download') await gate.promise;
        return { url: 'blob:b7', isObjectUrl: true };
      },
    });
    Object.assign(ctx.state, { engineMode: 'python', pythonRunId: 'run-a' });

    const run = ctx.runSelectedBranches();
    await flush();
    ctx.resetUploadState();
    gate.resolve();
    await run;

    assert.equal(ctx.state.manifest, null);
    assert.equal(ctx.state.artifacts.length, 0);
    assert.match(ctx.shown.join(), /discarded/);
    if (when === 'asset download') assert.ok(ctx.revoked.includes('blob:b7'));
  });
}

// exportSelectedWindowVideoClip on the Python engine, held at its export request.
function windowExport() {
  const ctx = page('exportSelectedWindowVideoClip', 'downloadUrlSafe');
  const reply = deferred();
  const link = fakeEl();
  let downloads = 0, fetchCalls = 0;
  link.click = () => { downloads++; };
  link.remove = () => {};
  Object.assign(ctx, {
    isQuadConvexAndValid: () => true,
    orderQuadClockwise: (q) => q,
    scaleQuad: (q) => q,
    getSamplingSettings: () => ({ frameStep: 1, maxFrames: 0, allFrames: true, samplingMode: 'step', adjustFps: true }),
    getApiUrl: () => '',
    getApiHeaders: () => ({}),
    sourceFpsHint: () => ({}),
    fetch: () => (++fetchCalls === 1 ? reply.promise : Promise.resolve({ ok: true, blob: async () => ({}) })),
    document: { createElement: () => link, body: { appendChild() {} } },
  });
  Object.assign(ctx.state, { engineMode: 'python', pythonRunId: 'run-a' });
  const run = ctx.exportSelectedWindowVideoClip();
  const answer = () => reply.resolve({
    ok: true,
    json: async () => ({ url: '/x.mp4', width: 4, height: 4, frames_exported: 2, fps: 25, sha256: SHA_A }),
  });
  return { ctx, link, run, answer, downloads: () => downloads };
}

test('a window export is named after the run it was requested for', async () => {
  const x = windowExport();
  await flush();
  x.ctx.state.pythonRunId = 'run-b';
  x.answer();
  await x.run;

  assert.equal(x.link.download, 'mirrorlab_window_run-a.mp4');
});

test('a window export overtaken by a new source is not downloaded', async () => {
  const x = windowExport();
  await flush();
  x.ctx.resetUploadState();
  x.answer();
  await x.run;

  assert.equal(x.downloads(), 0);
});

test('the synthetic clip has no frames to run on until its hash is known', async () => {
  const ctx = page('generateSyntheticMirrorClip');
  const hash = deferred();
  const context2d = new Proxy({}, {
    get: (_, key) => (key === 'getImageData'
      ? (x, y, w, h) => ({ data: new Uint8ClampedArray(w * h * 4) })
      : () => ({ addColorStop() {} })),
    set: () => true,
  });
  Object.assign(ctx, {
    document: { createElement: () => ({ getContext: () => context2d }) },
    ImageData: class { constructor(w, h) { Object.assign(this, { width: w, height: h, data: new Uint8ClampedArray(w * h * 4) }); } },
    computeSha256Hex: () => hash.promise,
    runBrowserPreAnalysis() {},
    renderStageFrame() {},
  });
  ctx.state.simParams = { transmission: 14, ghostPx: 8, parallaxPx: 10, noiseSigma: 4 };

  const run = ctx.generateSyntheticMirrorClip();
  await flush();
  assert.equal(ctx.state.frames.length, 0);

  hash.resolve(SHA_B);
  await run;
  assert.equal(ctx.state.frames.length, 28);
  assert.equal(ctx.state.uploadedSha, SHA_B);
});

test('the browser manifest carries every key of the shared manifest schema', async () => {
  const { ctx, reply, run } = browserRun();
  await flush();
  reply();
  await run;
  const m = ctx.state.manifest;
  const missing = [...ctx.MANIFEST_COMMON_KEYS].filter((k) => !(k in m));
  assert.deepEqual(missing, []);
  assert.equal(m.manifest_schema, ctx.MANIFEST_SCHEMA);
  assert.deepEqual([...m.branch_errors], []);
  assert.equal(m.source_integrity.status, 'verified');
  assert.equal(m.source_integrity.sha256_at_job_end, SHA_A);
  assert.deepEqual([...m.export_audit_log], []);
});

test('exports made earlier for the same source are listed in the run manifest, others are not', async () => {
  const { ctx, reply, run } = browserRun();
  ctx.state.exportLog.push({ file_name: 'mine.webm', source_sha256: SHA_A }, { file_name: 'other.webm', source_sha256: SHA_B });
  await flush();
  reply();
  await run;
  assert.deepEqual([...ctx.state.manifest.export_audit_log].map((e) => e.file_name), ['mine.webm']);
});

for (const [name, hashes, when] of [
  ['at run start', [SHA_B], 'run start'],
  ['at run end', [SHA_A, SHA_B], 'run end'],
  ['because the file cannot be re-read', [null], 'run start'],
]) {
  test(`a source that changed ${name} seals nothing and keeps the previous results`, async () => {
    const { ctx, reply, run } = browserRun({}, {
      computeSha256OfFileStreaming: async () => {
        const h = hashes.shift() ?? null;
        if (h === null) throw new Error('NotReadableError');
        return h;
      },
    });
    reply();
    await run;
    assert.equal(ctx.state.manifest.run_id, 'previous');
    assert.equal(ctx.state.artifacts[0].id, 'old');
    assert.ok(ctx.shown.some((m) => m.includes('Source integrity') && m.includes(when)), ctx.shown.join(' | '));
  });
}

test('a source with no file behind it is recorded as unverified', () => {
  const ctx = page();
  assert.equal(ctx.sourceIntegrityRecord({ sha256: SHA_A }, null, null).status, 'unverified');
});

test('the run estimate counts real video outputs and streams above the limit', () => {
  const ctx = page();
  assert.equal(ctx.countVideoOutputs(['B1_HOMOGRAPHY_RPCA', 'B11_DARK_ENVELOPE']), 4);
  const rect = 440 * 340, crop = 640 * 480;
  const whole = ctx.estimateRunBytes(60, crop, rect, 4), streamed = ctx.estimateRunBytes(61, crop, rect, 4);
  assert.ok(streamed < whole, 'one more frame switches to the streamed model');
  for (const free of [2e8, 1e9, 4e9]) {
    const n = ctx.maxRunFramesWithin(free, crop, rect, 4);
    assert.ok(n === 0 || ctx.estimateRunBytes(n, crop, rect, 4) <= free);
    assert.ok(ctx.estimateRunBytes(n + 1, crop, rect, 4) > free || n + 1 === 61);
  }
});
