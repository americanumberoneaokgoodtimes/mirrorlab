import test from 'node:test';
import assert from 'node:assert/strict';
import { loadPage } from './harness.mjs';

const fakeEl = () => ({
  textContent: '', value: '', disabled: false, style: {},
  classList: { add() {}, remove() {}, toggle() {} },
});

// Page context with the named declarations, a permissive DOM and no-op UI helpers.
function page(...names) {
  const ctx = loadPage('resetUploadState', 'clearArtifactsAndRevokeUrls', ...names);
  const els = {};
  Object.assign(ctx, {
    $: (id) => (els[id] ??= fakeEl()),
    _imgCache: new Map(),
    stageCanvas: { width: 4, height: 4 },
    stageCtx: { clearRect() {} },
    closeImportRangeModal() {},
    syncRemoteRunButtons() {},
    syncReimportButton() {},
    syncTrimControlsToFrames() {},
    populateResultsTab() {},
    addLog() {},
    showToast() {},
    state: { uploadGeneration: 0, artifacts: [], frames: [], engineMode: 'browser' },
  });
  return ctx;
}

const deferred = () => {
  let resolve;
  const promise = new Promise((r) => { resolve = r; });
  return { promise, resolve };
};
const flush = () => new Promise((r) => setImmediate(r));

test('resetUploadState clears everything that belongs to the previous source', () => {
  const ctx = page();
  Object.assign(ctx.state, {
    uploadGeneration: 3,
    uploadedFile: { name: 'old.avi' },
    uploadedBuffer: new ArrayBuffer(8),
    uploadedSha: 'a'.repeat(64),
    uploadedProbe: { detectedFps: 25 },
    lastImportOpts: { scope: 'frame_range' },
    artifacts: [{ id: 'b1_rpca' }],
    manifest: { source_sha256: 'a'.repeat(64) },
    roiQuad: [[0, 0], [1, 0], [1, 1], [0, 1]],
    pythonRunId: 'run-old',
    frames: [{}],
    frameTimes: [0],
  });

  const gen = ctx.resetUploadState();

  const s = ctx.state;
  for (const k of ['uploadedFile', 'uploadedBuffer', 'uploadedProbe', 'lastImportOpts',
    'manifest', 'roiQuad', 'pythonRunId']) {
    assert.equal(s[k], null, k);
  }
  assert.equal(s.uploadedSha, '');
  assert.equal(s.artifacts.length, 0);
  assert.equal(s.frames.length, 0);
  assert.equal(s.frameTimes.length, 0);
  assert.equal(gen, 4);
  assert.equal(s.uploadGeneration, 4);
});

const file = (name, bytes, read) => ({
  name, type: '', size: bytes.byteLength,
  arrayBuffer: read || (async () => bytes),
});

const uploadPage = () => {
  const ctx = page('handleFileUpload');
  Object.assign(ctx, {
    computeSha256Hex: async (buf) => `sha-of-${new Uint8Array(buf)[0]}`.padEnd(64, '0'),
    computeSha256OfFileStreaming: async () => 'streamed'.padEnd(64, '0'),
    indexMjpegSlicesInBrowser: (buf) => [[0, buf.byteLength]],
    fpsReportLine: () => '',
    opened: 0,
    openImportRangeModal() { ctx.opened++; },
  });
  return ctx;
};

test('a file over 64 MB is scanned from its own bytes, not the previous buffer', async () => {
  const ctx = uploadPage();
  await ctx.handleFileUpload(file('a.mjpg', Uint8Array.of(1).buffer));
  const big = file('b.mjpg', Uint8Array.of(2, 2).buffer);
  big.size = 65 * 1024 * 1024;

  await ctx.handleFileUpload(big);

  assert.equal(new Uint8Array(ctx.state.uploadedBuffer)[0], 2);
});

test('an upload overtaken by a newer one writes nothing', async () => {
  const ctx = uploadPage();
  const slow = deferred();
  const first = ctx.handleFileUpload(file('a.mjpg', Uint8Array.of(1).buffer, () => slow.promise));
  await ctx.handleFileUpload(file('b.mjpg', Uint8Array.of(2).buffer));

  slow.resolve(Uint8Array.of(1).buffer);
  await first;

  assert.equal(ctx.state.uploadedFile.name, 'b.mjpg');
  assert.equal(new Uint8Array(ctx.state.uploadedBuffer)[0], 2);
  assert.match(ctx.state.uploadedSha, /^sha-of-2/);
  assert.equal(ctx.opened, 1);
});

test('a backend analysis that arrives after a newer upload is dropped', async () => {
  const ctx = page('uploadAndAnalyzeOnPythonBackend', 'applyPythonAnalyzeResponse');
  const response = deferred();
  Object.assign(ctx, {
    URLSearchParams,
    FormData: class { append() {} },
    fetch: () => response.promise,
    getApiUrl: () => '',
    getApiHeaders: () => ({}),
    sourceFpsHint: () => ({}),
  });
  const pending = ctx.uploadAndAnalyzeOnPythonBackend({ name: 'a.avi' });
  await flush();
  ctx.resetUploadState();

  response.resolve({
    ok: true,
    json: async () => ({ run_id: 'run-a', analysis: { preview_frames: [] }, media: {} }),
  });

  assert.equal(await pending, false);
  assert.equal(ctx.state.pythonRunId, null);
  assert.equal(ctx.state.uploadedProbe, null);
});

test('a browser import overtaken by a new source applies no frames', async () => {
  const ctx = page('executeImportWithOptions');
  const decode = deferred();
  Object.assign(ctx, { decodeHtml5VideoFramesRange: () => decode.promise });
  ctx.state.uploadedFile = { name: 'a.avi' };
  const pending = ctx.executeImportWithOptions({ scope: 'all', targetFps: 0 });
  ctx.resetUploadState();

  decode.resolve({ frames: [{ width: 2, height: 2 }], frameTimes: [0], duration: 1 });
  await pending;

  assert.equal(ctx.state.frames.length, 0);
  assert.equal(ctx.state.roiQuad, null);
});
