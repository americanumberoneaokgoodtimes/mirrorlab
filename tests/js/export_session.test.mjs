import test from 'node:test';
import assert from 'node:assert/strict';
import { loadPage } from './harness.mjs';

// T4.7: export is lazy, single-session, cancellable, warns in a background tab and records a private canvas.
const NAMES = ['EXPORT_BUTTON_IDS', 'exportSessionState', 'startExportSession', 'recordFramesToVideoDownload', 'exportTiming'];

function setup({ hiddenAfter = Infinity } = {}) {
  const ctx = loadPage(...NAMES);
  const buttons = {};
  for (const id of ctx.EXPORT_BUTTON_IDS ?? ['btn-export-window-clip', 'btn-export-webm']) buttons[id] = { innerHTML: id + ' label', textContent: '', disabled: false };
  ctx.$ = (id) => buttons[id];
  const logs = [], toasts = [];
  ctx.addLog = (m, l) => logs.push([l, m]);
  ctx.showToast = (m, l) => toasts.push([l, m]);
  ctx.recordExportAudit = async () => null;
  ctx.pickSupportedRecorderMime = () => ({ mimeType: 'video/webm', ext: 'webm', blobType: 'video/webm' });
  ctx.waitForNextFrameSlot = async () => {};
  ctx.document = { hidden: false, createElement: () => ({ click() {} }) };
  ctx.URL = { createObjectURL: () => 'blob:x', revokeObjectURL() {} };
  ctx.setTimeout = () => {};
  ctx.Blob = class { constructor(parts) { this.size = parts.length; } };
  ctx.MediaRecorder = class {
    constructor() { this.mimeType = 'video/webm'; }
    start() {}
    stop() { this.ondataavailable({ data: { size: 1 } }); setTimeout(() => this.onstop(), 0); }
  };
  ctx.setTimeout = setTimeout;
  const requested = [];
  const canvas = { captureStream: () => ({ getVideoTracks: () => [{ requestFrame: () => requested.push(1) }] }) };
  return { ctx, buttons, logs, toasts, canvas, requested, hiddenAfter };
}

test('frames are produced one at a time and handed to the recorder in order', async () => {
  const { ctx, canvas } = setup();
  const live = new Set();
  let peak = 0;
  const drawn = [];
  await ctx.recordFramesToVideoDownload({
    canvas, frameCount: 40, fpsOut: 10, filenameBase: 'x',
    drawFrame: (i) => { live.clear(); live.add(i); peak = Math.max(peak, live.size); drawn.push(i); },
  });
  assert.deepEqual(drawn, Array.from({ length: 40 }, (_, i) => i));
  assert.equal(peak, 1);
});

test('a session disables the other export button, shows progress, and restores both afterwards', async () => {
  const { ctx, canvas, buttons } = setup();
  const s = ctx.startExportSession('btn-export-window-clip');
  assert.ok(s);
  assert.equal(buttons['btn-export-webm'].disabled, true);
  assert.equal(buttons['btn-export-window-clip'].disabled, false, 'the active button stays clickable as the cancel button');
  const seen = [];
  await ctx.recordFramesToVideoDownload({
    canvas, frameCount: 3, fpsOut: 10, filenameBase: 'x', session: s,
    drawFrame: () => seen.push(buttons['btn-export-window-clip'].textContent),
  });
  assert.deepEqual(seen, ['Cancel export', 'Cancel export (1/3)', 'Cancel export (2/3)']);  // text before each frame is the previous progress
  assert.equal(buttons['btn-export-window-clip'].textContent, 'Cancel export (3/3)');
  s.end();
  assert.equal(buttons['btn-export-window-clip'].innerHTML, 'btn-export-window-clip label');
  assert.equal(buttons['btn-export-webm'].disabled, false);
  assert.equal(ctx.exportSessionState.active, null);
});

test('a second click during an export asks the running one to cancel and starts nothing', () => {
  const { ctx } = setup();
  const s = ctx.startExportSession('btn-export-webm');
  assert.equal(ctx.startExportSession('btn-export-webm'), null);
  assert.equal(s.cancel, true);
  assert.equal(ctx.startExportSession('btn-export-window-clip'), null, 'no second export of any kind');
  s.end();
  assert.ok(ctx.startExportSession('btn-export-webm'));
});

test('cancelling stops the loop early, downloads nothing and throws a recognisable error', async () => {
  const { ctx, canvas } = setup();
  const s = ctx.startExportSession('btn-export-window-clip');
  const drawn = [];
  let downloads = 0;
  ctx.document.createElement = () => ({ click() { downloads++; } });
  await assert.rejects(
    ctx.recordFramesToVideoDownload({
      canvas, frameCount: 50, fpsOut: 10, filenameBase: 'x', session: s,
      drawFrame: (i) => { drawn.push(i); if (i === 4) s.cancel = true; },
    }),
    (e) => e.exportCancelled === true,
  );
  assert.deepEqual(drawn, [0, 1, 2, 3, 4]);
  assert.equal(downloads, 0);
  s.end();
});

test('a background tab produces one warning, not one per frame', async () => {
  const { ctx, canvas, logs, toasts } = setup();
  const s = ctx.startExportSession('btn-export-window-clip');
  await ctx.recordFramesToVideoDownload({
    canvas, frameCount: 10, fpsOut: 10, filenameBase: 'x', session: s,
    drawFrame: (i) => { if (i === 3) ctx.document.hidden = true; },
  });
  assert.equal(logs.filter(([l, m]) => l === 'WARN' && /background/.test(m)).length, 1);
  assert.equal(toasts.filter(([, m]) => /visible/.test(m)).length, 1);
  s.end();
});

test('paintCompareFrame draws onto the canvas it is given and leaves the live comparator alone', () => {
  const ctx = loadPage('paintCompareFrame');
  const calls = [];
  const mk = (name, w = 0, h = 0) => {
    const c = { name, width: w, height: h };
    const g = new Proxy({}, { get: (_, k) => (k === 'measureText' ? () => ({ width: 10 }) : (...a) => calls.push([name, String(k), a.length])), set: () => true });
    c.getContext = () => g;
    return c;
  };
  const live = mk('live', 1, 1), target = mk('target'), offL = mk('offL', 8, 6), offR = mk('offR', 8, 6);
  ctx.compareCanvas = live;
  ctx.drawArtifactFrameToOffscreen = () => true;
  const ok = ctx.paintCompareFrame(target, offL, offR, { title: 'L' }, { title: 'R' }, 2, 0.25);
  assert.equal(ok, true);
  assert.deepEqual([target.width, target.height], [8, 6]);
  assert.deepEqual([live.width, live.height], [1, 1]);
  assert.ok(calls.length > 5 && calls.every(([n]) => n === 'target'));
  ctx.drawArtifactFrameToOffscreen = (a, i, c) => c !== offR;
  assert.equal(ctx.paintCompareFrame(target, offL, offR, { title: 'L' }, { title: 'R' }, 2, 0.25), false);
});

test('an exported video is hashed (whole blob) and logged; the sealed Python manifest is not amended', async () => {
  const ctx = loadPage('recordExportAudit', 'subtleSha256State');
  ctx.state = { exportLog: [], engineMode: 'browser', uploadedSha: 'S1', uploadedFile: { name: 'a.avi' }, manifest: { source_sha256: 'S1' } };
  ctx.computeSha256OfFileStreaming = async (b) => 'f'.repeat(64);
  ctx.$ = () => ({ textContent: '' });
  const logs = [];
  ctx.addLog = (m, l) => logs.push([l, m]);
  const blob = { type: 'video/webm', size: 1234 };
  const e = await ctx.recordExportAudit(blob, 'x.webm', 'browser_video_export');
  assert.equal(e.sha256, 'f'.repeat(64));
  assert.equal(e.size_bytes, 1234);
  assert.equal(e.source_sha256, 'S1');
  assert.match(e.note, /re-encod/i);
  assert.equal(ctx.state.exportLog.length, 1);
  assert.equal(ctx.state.manifest.export_audit_log.length, 1);
  ctx.state.engineMode = 'python';
  await ctx.recordExportAudit(blob, 'y.webm', 'browser_video_export');
  assert.equal(ctx.state.exportLog.length, 2);
  assert.equal(ctx.state.manifest.export_audit_log.length, 1, 'a Python manifest is left as the server sealed it');
  ctx.computeSha256OfFileStreaming = async () => { throw new Error('boom'); };
  assert.equal(await ctx.recordExportAudit(blob, 'z.webm', 'k'), null);
  assert.equal(logs.at(-1)[0], 'WARN');
});
