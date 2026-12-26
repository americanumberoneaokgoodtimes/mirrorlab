// Audit G-17 / plan task 30: a browser run must never analyse the Python server's lossy previews under the
// original file's SHA-256, and a Python run with no source must not fall back to demo frames.
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';

const page = fs.readFileSync(new URL('../../index.html', import.meta.url), 'utf8');

test('only the server-preview assignment marks the frames as previews', () => {
  const assigns = [...page.matchAll(/state\.frames = ([^;]+);\s*\n\s*state\.framesServerPreview = (true|false);/g)];
  assert.ok(assigns.length >= 7, `expected every state.frames assignment to set the flag, found ${assigns.length}`);
  const trues = assigns.filter((m) => m[2] === 'true');
  assert.equal(trues.length, 1);
  assert.equal(trues[0][1], 'previewFrames');
  // every assignment of state.frames carries the flag
  const all = [...page.matchAll(/^\s*state\.frames = [^;]+;/gm)].length;
  assert.equal(all, assigns.length, 'a state.frames assignment does not set framesServerPreview');
});

test('runSelectedBranches refuses a browser run on server previews and a Python run without a source', () => {
  const start = page.indexOf('async function runSelectedBranches()');
  const body = page.slice(start, start + 6000);
  assert.match(body, /if \(state\.framesServerPreview\) \{[\s\S]*?return;/);
  assert.doesNotMatch(body, /running Browser Engine on synthetic demo/);
  assert.match(body, /Linux Python API needs an uploaded media file[\s\S]*?return;/);
});

test('the WebGPU B4 path wraps its work in error scopes and falls back to the CPU on an error (plan task 35)', () => {
  const start = page.indexOf('async function runB4WebGpu(');
  const body = page.slice(start, start + 9000);
  assert.match(body, /pushErrorScope/);
  assert.match(body, /'out-of-memory', 'validation'/);
  assert.match(body, /popErrorScope/);
  assert.match(body, /throw new Error\('WebGPU reported '/);
  // the caller turns any exception into the CPU path and records why
  assert.match(page, /CPU \(JavaScript; WebGPU failed: /);
});

test('jpegDimensions reads the frame size from a raw MJPEG slice (plan task 38)', async () => {
  const { loadPage } = await import('./harness.mjs');
  const { jpegDimensions } = loadPage('jpegDimensions');
  const sof = (w, h, marker = 0xC0) => [0xFF, marker, 0, 17, 8, h >> 8, h & 255, w >> 8, w & 255, 3, 1, 0x22, 0, 2, 0x11, 1, 3, 0x11, 1];
  const app0 = [0xFF, 0xE0, 0, 16, 74, 70, 73, 70, 0, 1, 1, 0, 0, 1, 0, 1, 0, 0];
  const dqt = [0xFF, 0xDB, 0, 4, 0, 1];
  const slice = Uint8Array.from([0xFF, 0xD8, ...app0, ...dqt, ...sof(1920, 1080), 0xFF, 0xDA, 0, 2, 0xFF, 0xD9]);
  assert.deepEqual({ ...jpegDimensions(slice) }, { w: 1920, h: 1080 });
  const prog = Uint8Array.from([0xFF, 0xD8, ...sof(640, 360, 0xC2), 0xFF, 0xD9]);
  assert.deepEqual({ ...jpegDimensions(prog) }, { w: 640, h: 360 });
  assert.equal(jpegDimensions(Uint8Array.from([0xFF, 0xD8, 0xFF, 0xDA, 0, 2, 0xFF, 0xD9])), null);
  assert.equal(jpegDimensions(Uint8Array.from([1, 2, 3, 4, 5, 6])), null);
  // both raw-MJPEG probes record the size, so the RAM gate stops assuming 640x480
  assert.match(page, /nativeW: jd\.w, nativeH: jd\.h/);
  assert.match(page, /nativeW: jd0 \? jd0\.w : 0/);
});

test('the browser manifest records the analysis size and the cap (plan task 24)', async () => {
  const { loadPage } = await import('./harness.mjs');
  const { describeAnalysisResolution, computeRectifiedDimensions } = loadPage('BROWSER_RECT_CAP', 'computeRectifiedDimensions', 'describeAnalysisResolution');
  const quad = [[0, 0], [1919, 0], [1919, 1079], [0, 1079]];
  const [w, h] = computeRectifiedDimensions(quad);
  const d = describeAnalysisResolution(quad, w, h);
  assert.deepEqual(Array.from(d.analysis_size_px), [w, h]);
  assert.deepEqual(Array.from(d.window_size_in_loaded_frames_px), [1919, 1079]);
  assert.ok(d.scale_applied < 0.25 && d.scale_applied > 0.2, String(d.scale_applied));
  assert.deepEqual(Array.from(d.cap_px), [440, 340]);
  assert.match(d.note, /Python engine only/);
  assert.match(page, /analysis_resolution: describeAnalysisResolution\(q, rectW, rectH\)/);
});

test('typing in the API URL does not drop the run id; committing a different URL does (plan task 36)', () => {
  const i = page.indexOf('const onApiUrlInput = () =>');
  assert.ok(i > 0);
  const body = page.slice(i, page.indexOf("$('api-token-input')", i));
  // the handler wired to every keystroke only saves; the one that resets the run id is wired to 'change'
  const wired = [...body.matchAll(/\$\('api-url-input'\)\.addEventListener\('(\w+)', (\w+)\)/g)].map((m) => [m[1], m[2]]);
  const onInput = wired.find((w) => w[0] === 'input')[1];
  const onChange = wired.find((w) => w[0] === 'change')[1];
  assert.notEqual(onInput, onChange, 'input and change must not share one handler');
  const fnBody = (name) => { const s = body.indexOf(`const ${name} = `); const e = body.slice(s + 10).search(/\n      (const |\$\()/); return body.slice(s, s + 10 + e); };
  assert.doesNotMatch(fnBody(onInput), /pythonRunId = null/);
  assert.match(fnBody(onChange), /pythonRunId = null/);
});

test('readCaseFields cleans the typed case number and examiner the way the server does (plan task 37)', async () => {
  const { loadPage } = await import('./harness.mjs');
  const ctx = loadPage('readCaseFields');
  const els = { 'case-id-input': { value: '  2026-0142\n(rev 2)\t ' }, 'examiner-input': { value: 'A. Examiner\u0000' } };
  ctx.$ = (id) => els[id];
  assert.deepEqual({ ...ctx.readCaseFields() }, { case_id: '2026-0142 (rev 2)', examiner: 'A. Examiner' });
  els['case-id-input'].value = '   '; els['examiner-input'].value = '';
  assert.deepEqual({ ...ctx.readCaseFields() }, { case_id: null, examiner: null });
  els['case-id-input'].value = 'x'.repeat(300);
  assert.equal(ctx.readCaseFields().case_id.length, 120);
  // the browser manifest, the contact sheet and the report all carry it
  assert.match(page, /case: caseInfo,\n\s+analysis_resolution/);
  assert.match(page, /Case \$\{caseInfo\.case_id \|\| 'not recorded'\} · Examiner/);
  assert.match(page, /\['Case number', d\.case\.case_id \|\| 'not recorded'\]/);
  assert.match(page, /case: man\.case \|\| null,/);
});

test('the forensic report prints the case number and examiner, and the Python request carries them (plan task 37)', async () => {
  const { loadPage } = await import('./harness.mjs');
  const ctx = loadPage('REPORT_SCHEMA', 'escapeHtml', 'applyH3', 'invertH3', 'annotationMapping', 'makeAnnotation', 'annotationPoint', 'buildForensicReportHtml');
  const base = { generatedUtc: 'x', version: 'v', engine: 'browser', source: { file: 'a.avi', sha256: 'ab', fps: 25, fpsOrigin: 'container' }, runId: 'r', branches: [], roiQuad: null, artifacts: [], annotations: [], exports: [], engineNotes: [] };
  const withCase = ctx.buildForensicReportHtml({ ...base, case: { case_id: '2026-0142', examiner: 'A. Examiner' } });
  assert.match(withCase, /Case number[\s\S]{0,80}2026-0142/);
  assert.match(withCase, /Examiner[\s\S]{0,80}A\. Examiner/);
  assert.doesNotMatch(ctx.buildForensicReportHtml({ ...base, case: { case_id: null, examiner: null } }), /Case number/);
  assert.doesNotMatch(ctx.buildForensicReportHtml(base), /Case number/);
  assert.match(page, /mask_outside_roi: maskOutside,\n\s+\.\.\.readCaseFields\(\),/);
});

test('engine mode cannot be switched while a run is active', async () => {
  const { loadPage } = await import('./harness.mjs');
  const ctx = loadPage('setEngineMode', 'setRunActive');
  const els = {};
  const fake = () => ({ classList: { toggle() {} }, style: {}, disabled: false, className: '' });
  ctx.$ = (id) => (els[id] ??= fake());
  ctx.state = { engineMode: 'browser', runActive: false };
  ctx.syncEngineOnlyControls = () => {};
  ctx.syncRemoteRunButtons = () => {};
  ctx.syncReimportButton = () => {};
  ctx.updateWindowSeatGate = () => {};
  ctx.pingPythonApi = () => {};
  ctx.setRunActive(true);
  assert.equal(els['btn-engine-browser'].disabled, true);
  assert.equal(els['btn-engine-python'].disabled, true);
  ctx.setEngineMode('python');
  assert.equal(ctx.state.engineMode, 'browser');
  ctx.setRunActive(false);
  ctx.setEngineMode('python');
  assert.equal(ctx.state.engineMode, 'python');
});
