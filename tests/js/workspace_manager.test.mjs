import test from 'node:test';
import assert from 'node:assert/strict';
import { loadPage } from './harness.mjs';

// T5.1: remote workspace manager (list / reopen without upload / delete) and the bundle source toggle.
const NAMES = ['workspaceQuotaInfo', 'workspaceRows', 'evidenceBundleUrl', 'refreshWorkspaceList', 'renderWorkspaceList', 'openRemoteWorkspace',
  'downloadWorkspaceBundle', 'deleteRemoteRunById'];

class El {
  constructor(tag) { this.tag = tag; this.children = []; this.style = {}; this.listeners = {}; this.className = ''; this.textContent = ''; this.disabled = false; this.checked = false; }
  append(...c) { this.children.push(...c); }
  appendChild(c) { this.children.push(c); return c; }
  replaceChildren(...c) { this.children = c; }
  addEventListener(t, f) { this.listeners[t] = f; }
  all() { return [this, ...this.children.flatMap((c) => c.all())]; }
}

function setup(over = {}) {
  const ctx = loadPage(...NAMES);
  const els = {};
  ctx.$ = (id) => (els[id] ??= new El(id));
  ctx.document = { createElement: (t) => new El(t) };
  ctx.state = { engineMode: 'python', pythonRunId: null, runActive: false, uploadGeneration: 1, frames: [{}, {}], fps: 15, ...over };
  ctx.getApiUrl = () => 'http://srv:8000';
  ctx.getApiHeaders = () => ({ 'X-MirrorLab-Token': 't' });
  const logs = [], toasts = [], calls = [];
  ctx.addLog = (m, l) => logs.push([l, m]); ctx.showToast = (m, l) => toasts.push([l, m]);
  ctx.setTimeout = () => 1; ctx.clearTimeout = () => {};
  ctx.encodeURIComponent = encodeURIComponent;
  return { ctx, els, logs, toasts, calls };
}

const RUNS = {
  runs: [
    { run_id: '20260101T000000Z_aaaaaaaa', source_file: '<img src=x onerror=alert(1)>.mp4', size_mb: 12.34, has_manifest: true, active: false, modified_utc: '2026-01-01T10:20:30.5+00:00' },
    { run_id: '20260102T000000Z_bbbbbbbb', source_file: null, size_mb: 1, has_manifest: false, active: true, modified_utc: null },
  ],
  total_size_mb: 512, max_runs_gb: 2, quota_action: 'prune_oldest',
};

test('quota: used / limit bar, no bar without a quota, clamped at 100', () => {
  const { ctx } = setup();
  const q = ctx.workspaceQuotaInfo(RUNS);
  assert.equal(q.pct, 25);
  assert.match(q.text, /512\.0 MB of 2 GB quota \(25%\).*prune_oldest/);
  assert.equal(ctx.workspaceQuotaInfo({ total_size_mb: 5, max_runs_gb: 0 }).pct, null);
  assert.equal(ctx.workspaceQuotaInfo({ total_size_mb: 99999, max_runs_gb: 1 }).pct, 100);
  assert.equal(ctx.workspaceQuotaInfo(null).usedMb, 0);
});

test('rows are normalised; missing fields get readable placeholders', () => {
  const { ctx } = setup();
  const rows = ctx.workspaceRows(RUNS);
  assert.equal(rows[0].modified, '2026-01-01 10:20:30 UTC');
  assert.equal(rows[1].sourceFile, '(no source file)');
  assert.equal(rows[1].modified, '—');
  assert.equal(rows[1].active, true);
  assert.deepEqual([...ctx.workspaceRows({})], []);
});

test('the bundle URL carries include_source only when asked, and the id is encoded', () => {
  const { ctx } = setup();
  assert.equal(ctx.evidenceBundleUrl('http://h', 'r1', false), 'http://h/api/runs/r1/bundle.zip');
  assert.equal(ctx.evidenceBundleUrl('http://h', 'r1', true), 'http://h/api/runs/r1/bundle.zip?include_source=1');
  assert.equal(ctx.evidenceBundleUrl('http://h', 'a/b', false), 'http://h/api/runs/a%2Fb/bundle.zip');
});

test('the list shows each run with Load / Bundle / Delete, badges, and a source name only as text', () => {
  const { ctx, els } = setup({ pythonRunId: '20260101T000000Z_aaaaaaaa' });
  ctx.renderWorkspaceList(RUNS);
  const list = els['ws-list'];
  assert.equal(list.children.length, 2);
  const all = list.all();
  const texts = all.map((e) => e.textContent);
  assert.ok(texts.includes('<img src=x onerror=alert(1)>.mp4'), 'file name present as plain text');
  assert.ok(all.every((e) => e.tag !== 'img'), 'never parsed as markup');
  assert.ok(texts.includes('LOADED') && texts.includes('JOB RUNNING'));
  const loads = all.filter((e) => e.textContent === 'Load');
  assert.equal(loads[0].disabled, true, 'the run already on screen cannot be loaded again');
  assert.equal(loads[1].disabled, false);
  assert.equal(els['ws-quota-bar'].style.width, '25%');
});

test('every button on a listed row runs its click handler without throwing', async () => {
  const { ctx, els } = setup();
  ctx.openRemoteWorkspace = async () => {};
  ctx.downloadWorkspaceBundle = async () => {};
  ctx.deleteRemoteRunById = async () => true;
  ctx.refreshWorkspaceList = () => {};
  ctx.renderWorkspaceList(RUNS);
  const buttons = els['ws-list'].all().filter((e) => e.tag === 'button');
  assert.ok(buttons.length >= 6, 'Load, Bundle and Delete for both runs');
  for (const b of buttons) await b.listeners.click({ stopPropagation() {}, preventDefault() {} });
});

test('outside Python mode the list is empty and says why', async () => {
  const { ctx, els } = setup({ engineMode: 'browser' });
  await ctx.refreshWorkspaceList();
  assert.equal(els['ws-list'].children.length, 0);
  assert.match(els['ws-quota-text'].textContent, /Python API mode/);
});

test('reopening POSTs to reimport_range with only the run id (no upload) and applies the response', async () => {
  const { ctx, logs } = setup();
  const reqs = [];
  ctx.resetUploadState = () => 2;
  ctx.fetch = async (url, opt) => {
    reqs.push([url, opt && opt.method, opt && opt.body]);
    if (url.endsWith('/api/reimport_range')) return { ok: true, json: async () => ({ run_id: 'R', media: { sha256: 'ab'.repeat(32) } }) };
    if (url.endsWith('/manifest.json')) return { ok: true, json: async () => ({ output_fps: 12, artifacts: [] }) };
    throw new Error('unexpected ' + url);
  };
  let applied = null, published = null;
  ctx.state.uploadGeneration = 2;
  ctx.applyPythonAnalyzeResponse = async (d, name, gen) => { applied = [d.run_id, name, gen]; };
  ctx.buildPythonRunArtifacts = async () => {};
  ctx.publishRunResults = (a, m, fps) => { published = [a.length, m.output_fps, fps]; };
  ctx.revokeArtifactUrls = () => {};
  ctx.refreshWorkspaceList = () => {};
  await ctx.openRemoteWorkspace({ runId: 'R', sourceFile: 'clip.mp4', hasManifest: true });
  assert.deepEqual(reqs[0], ['http://srv:8000/api/reimport_range', 'POST', JSON.stringify({ run_id: 'R' })]);
  assert.deepEqual(applied, ['R', 'clip.mp4', 2]);
  assert.equal(ctx.state.uploadedSha, 'ab'.repeat(32));
  assert.equal(ctx.state.uploadedFile, null);
  assert.deepEqual(published, [0, 12, 12]);
  assert.ok(logs.some(([l, m]) => l === 'SUCCESS' && /without re-uploading/.test(m)));
});

test('a manifest that cannot be read does not stop the workspace from opening', async () => {
  const { ctx, logs } = setup();
  ctx.resetUploadState = () => 2; ctx.state.uploadGeneration = 2;
  ctx.fetch = async (url) => (url.endsWith('/api/reimport_range')
    ? { ok: true, json: async () => ({ run_id: 'R', media: { sha256: 'c'.repeat(64) } }) }
    : { ok: false, status: 404 });
  ctx.applyPythonAnalyzeResponse = async () => {};
  ctx.refreshWorkspaceList = () => {};
  await ctx.openRemoteWorkspace({ runId: 'R', sourceFile: 's', hasManifest: true });
  assert.ok(logs.some(([l, m]) => l === 'WARN' && /previous results could not be listed/.test(m)));
  assert.ok(logs.some(([l]) => l === 'SUCCESS'));
});

test('loading is refused while a pipeline runs', async () => {
  const { ctx, toasts } = setup({ runActive: true });
  ctx.fetch = async () => { throw new Error('must not fetch'); };
  await ctx.openRemoteWorkspace({ runId: 'R', sourceFile: 's', hasManifest: false });
  assert.equal(toasts[0][0], 'warn');
});

test('deleting another workspace leaves the one on screen alone; deleting the loaded one clears it', async () => {
  const { ctx } = setup({ pythonRunId: 'MINE' });
  const urls = [];
  ctx.fetch = async (url, o) => { urls.push([url, o.method]); return { ok: true }; };
  let cleared = 0;
  ctx.clearArtifactsAndRevokeUrls = () => cleared++; ctx.populateResultsTab = () => {}; ctx.syncRemoteRunButtons = () => {}; ctx.syncReimportButton = () => {};
  assert.equal(await ctx.deleteRemoteRunById('OTHER'), true);
  assert.equal(ctx.state.pythonRunId, 'MINE'); assert.equal(cleared, 0);
  assert.equal(await ctx.deleteRemoteRunById('MINE'), true);
  assert.equal(ctx.state.pythonRunId, null); assert.equal(cleared, 1);
  assert.deepEqual(urls.map((u) => u[1]), ['DELETE', 'DELETE']);
  ctx.fetch = async () => ({ ok: false, status: 409, text: async () => 'busy' });
  assert.equal(await ctx.deleteRemoteRunById('X'), false);
});

test('the bundle button of a listed run honours the include-source checkbox and goes through downloadUrlSafe', async () => {
  const { ctx, els } = setup();
  const got = [];
  ctx.downloadUrlSafe = async (u, f) => got.push([u, f]);
  els['chk-bundle-include-source'] = Object.assign(new El('x'), { checked: true });
  await ctx.downloadWorkspaceBundle('R1');
  els['chk-bundle-include-source'].checked = false;
  await ctx.downloadWorkspaceBundle('R1');
  assert.deepEqual(got, [['http://srv:8000/api/runs/R1/bundle.zip?include_source=1', 'mirrorlab_evidence_R1.zip'], ['http://srv:8000/api/runs/R1/bundle.zip', 'mirrorlab_evidence_R1.zip']]);
});
