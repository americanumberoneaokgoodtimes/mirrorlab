// N-02 / N-14: a server job must stay visible and cancellable when the page loses contact, reloads or restarts.
import test from 'node:test';
import assert from 'node:assert/strict';
import { loadPage } from './harness.mjs';

const flush = () => new Promise((r) => setImmediate(r));

function page() {
  const els = {};
  const hidden = { value: true };
  const el = (id) => (els[id] ??= {
    textContent: '', value: '', disabled: false, checked: false, style: {},
    classList: {
      add: (c) => { if (id === 'btn-cancel-job' && c === 'hidden') hidden.value = true; },
      remove: (c) => { if (id === 'btn-cancel-job' && c === 'hidden') hidden.value = false; },
      toggle() {},
    },
  });
  const ctx = loadPage('runPipelineOnPythonBackend', 'rememberActiveJob', 'forgetActiveJob', 'recalledActiveJob',
    'cancelRemoteJob', 'httpErrorText', 'watchRemoteJob', 'resumeServerJobs', 'ACTIVE_JOB_KEY', 'OFFLINE_LIMIT_MS', 'assertSameSource',
    'backendTrimRange', 'readCaseFields');
  const store = new Map();
  const logs = [];
  const toasts = [];
  Object.assign(ctx, {
    $: el, els, hidden, logs, toasts, store,
    localStorage: { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, v), removeItem: (k) => store.delete(k) },
    orderQuadClockwise: (q) => q, scaleQuad: (q) => q, getApiUrl: () => '', getApiHeaders: () => ({}),
    sleepAbortable: async () => {}, setProgress() {}, addLog: (m, l) => logs.push([l || 'INFO', m]),
    showToast: (m, k) => toasts.push([k, m]), formatSec: (s) => `${s}s`, revokeArtifactUrls() {},
    buildPythonRunArtifacts: async () => {}, publishRunResults() {},
    setTimeout: (fn) => { fn(); return 0; },  // the follow loop's 2.5 s wait
    state: {
      uploadGeneration: 0, pythonRunId: 'run-a', roiQuad: [[0, 0], [3, 0], [3, 3], [0, 3]], width: 4, height: 4,
      nativeWidth: 4, nativeHeight: 4, frameTimes: [0, 1], trimStartIdx: 0, trimEndIdx: 1, totalDurationSec: 1,
      frames: [{}, {}], artifacts: [], activeJobId: null, remoteWatchJobId: null, runActive: false, lastImportOpts: null, fps: 10,
    },
  });
  return ctx;
}

const json = (body, status = 200) => ({ ok: status < 400, status, json: async () => body, text: async () => JSON.stringify(body) });
const done = { status: 'completed', progress: 100, logs: ['done'], manifest: { output_fps: 10, artifacts: [], warnings: [] } };

test('a connection outage shorter than the limit is survived and the job still completes', async () => {
  const ctx = page();
  let polls = 0;
  ctx.fetch = async (url) => {
    if (url.endsWith('/api/run')) return json({ job_id: 'j1' });
    polls++;
    if (polls <= 12) throw new TypeError('Failed to fetch');  // far more than the old 5 retries
    return json(done);
  };
  await ctx.runPipelineOnPythonBackend(['B7_SPECTRAL_CHROMA'], { frame_step: 1 }, false, 0);
  assert.equal(polls, 13);
  assert.equal(ctx.state.activeJobId, null);
  assert.equal(ctx.hidden.value, true);
  assert.equal(ctx.store.has('mirrorlab_active_job'), false, 'a finished job is forgotten');
});

test('a long outage ends the poll but keeps the job id, the Cancel button and the remembered job', async () => {
  const ctx = page();
  let t = 0;
  ctx.Date = { now: () => (t += 4 * 60 * 1000) };  // every call is four minutes later
  ctx.fetch = async (url) => {
    if (url.endsWith('/api/run')) return json({ job_id: 'j1' });
    throw new TypeError('Failed to fetch');
  };
  await assert.rejects(ctx.runPipelineOnPythonBackend(['B7_SPECTRAL_CHROMA'], { frame_step: 1 }, false, 0), /Lost contact/);
  assert.equal(ctx.state.activeJobId, 'j1');
  assert.equal(ctx.hidden.value, false, 'Cancel stays visible');
  assert.equal(JSON.parse(ctx.store.get('mirrorlab_active_job')).job_id, 'j1');
  assert.ok(ctx.logs.some(([, m]) => /may still be running/.test(m)));
});

test('a job the server no longer knows is dropped and Cancel is hidden', async () => {
  const ctx = page();
  ctx.fetch = async (url) => (url.endsWith('/api/run') ? json({ job_id: 'j1' }) : json({ detail: 'nf' }, 404));
  await assert.rejects(ctx.runPipelineOnPythonBackend(['B7_SPECTRAL_CHROMA'], { frame_step: 1 }, false, 0), /not found/);
  assert.equal(ctx.state.activeJobId, null);
  assert.equal(ctx.hidden.value, true);
});

test('after a reload an active server job is found, followed, and forgotten once it finishes', async () => {
  const ctx = page();
  ctx.store.set('mirrorlab_active_job', JSON.stringify({ run_id: 'run-a', job_id: 'j9', started: 1 }));
  let polls = 0;
  ctx.fetch = async (url) => {
    if (url.includes('/api/jobs?active=1')) return json({ jobs: [{ job_id: 'j9', run_id: 'run-a', status: 'running', progress: 40 }] });
    polls++;
    return json(polls < 3 ? { status: 'running', progress: 50, logs: ['B2'] } : { ...done });
  };
  await ctx.resumeServerJobs();
  await flush();
  for (let i = 0; i < 20 && ctx.state.remoteWatchJobId; i++) await flush();
  assert.equal(polls, 3);
  assert.equal(ctx.state.activeJobId, null);
  assert.equal(ctx.hidden.value, true);
  assert.equal(ctx.store.has('mirrorlab_active_job'), false);
  assert.ok(ctx.toasts.some(([, m]) => /Remote Workspaces/.test(m)));
});

test('a remembered job that is no longer active tells the user to load it from the workspaces', async () => {
  const ctx = page();
  ctx.store.set('mirrorlab_active_job', JSON.stringify({ run_id: 'run-a', job_id: 'j9', started: 1 }));
  ctx.fetch = async () => json({ jobs: [] });
  await ctx.resumeServerJobs();
  assert.equal(ctx.store.has('mirrorlab_active_job'), false);
  assert.ok(ctx.toasts.some(([, m]) => /finished while this page was away/.test(m)));
});

test('a remembered job for another server URL is not cleared when connecting to a different backend', async () => {
  const ctx = page();
  ctx.store.set('mirrorlab_active_job', JSON.stringify({ run_id: 'run-a', job_id: 'j9', api_url: 'http://other-host:8000', started: 1 }));
  ctx.fetch = async () => json({ jobs: [] });
  await ctx.resumeServerJobs();
  assert.equal(ctx.store.has('mirrorlab_active_job'), true);
  assert.equal(ctx.toasts.length, 0);
});

test('nothing is followed while this page is running its own job', async () => {
  const ctx = page();
  ctx.state.runActive = true;
  let called = false;
  ctx.fetch = async () => { called = true; return json({ jobs: [] }); };
  await ctx.resumeServerJobs();
  assert.equal(called, false);
});

test('API errors are shown as their message, not as raw JSON', async () => {
  const ctx = page();
  const reply = (status, body) => ({ status, text: async () => (typeof body === 'string' ? body : JSON.stringify(body)) });
  assert.equal(await ctx.httpErrorText(reply(507, { detail: 'Not enough disk space' })), 'HTTP 507: Not enough disk space');
  assert.equal(await ctx.httpErrorText(reply(409, { detail: 'Source integrity: MISMATCH' })), 'HTTP 409: Source integrity: MISMATCH');
  assert.equal(
    await ctx.httpErrorText(reply(422, { detail: [{ loc: ['body', 'params', 'frame_step'], msg: 'Value error, params.frame_step must be between 1 and 30 (got 0).' }] })),
    'HTTP 422: params.frame_step: Value error, params.frame_step must be between 1 and 30 (got 0).');
  assert.match(
    await ctx.httpErrorText(reply(409, { detail: { message: 'Evidence integrity check failed', problems: [{ path: 'a.png', status: 'mismatch' }] } })),
    /Evidence integrity check failed \(a\.png: mismatch\)/);
  assert.equal(await ctx.httpErrorText(reply(502, 'Bad gateway')), 'HTTP 502: Bad gateway');
});
