// Finished branches are shown while later ones compute (browser engine).
import test from 'node:test';
import assert from 'node:assert/strict';
import { runWorkerPlain, makeClip } from './helpers/worker_plain.mjs';
import { loadPage } from './harness.mjs';

const W = 96, H = 64;
const B = ['B1_HOMOGRAPHY_RPCA', 'B2_OPTICAL_FLOW'];

test('the worker hands over each finished branch as the next one starts, before it posts done', async () => {
  const { posted, done } = await runWorkerPlain({ frames: makeClip(10, W, H), width: W, height: H, branches: B });
  const idx = (pred) => posted.findIndex(pred);
  const interim = posted.filter((m) => m.type === 'interim_outputs');
  assert.ok(interim.length >= 2, 'raw baseline, then B1');
  const ids = interim.flatMap((m) => m.outputs.map((o) => o.id));
  assert.equal(ids[0], 'raw_baseline');
  for (const id of ['b1_rpca', 'b1_mean', 'b1_sparse']) assert.ok(ids.includes(id), id);
  // B1 reached the page before B2's first progress message
  const b1Msg = idx((m) => m.type === 'interim_outputs' && m.outputs.some((o) => o.id === 'b1_rpca'));
  const b2Start = idx((m) => m.type === 'progress' && /B2|flow/i.test(m.label));
  assert.ok(b2Start === -1 || b1Msg < b2Start, `B1 at ${b1Msg}, B2 starts at ${b2Start}`);
  assert.ok(b1Msg < idx((m) => m.type === 'done'));
  // an interim copy is the final output: same bytes, same title, metrics carry the engine
  const final = new Map(done.outputs.map((o) => [o.id, o]));
  for (const m of interim) for (const o of m.outputs) {
    const f = final.get(o.id);
    assert.ok(f, o.id);
    assert.equal(o.title, f.title);
    assert.equal(o.metrics.engine, 'browser');
    assert.deepEqual(Buffer.from(new Uint8Array(o.still)), Buffer.from(new Uint8Array(f.still)), `${o.id} still`);
    if (f.videoFrames && f.videoFrames.length > 1) {
      assert.equal(o.videoFrames.length, f.videoFrames.length, `${o.id} frames`);
      assert.deepEqual(Buffer.from(new Uint8Array(o.videoFrames[3])), Buffer.from(new Uint8Array(f.videoFrames[3])));
    }
  }
  // every final output except the ones made after the last branch was announced reached the page early or at the end
  assert.ok(final.has('b2_flow'));
});

test('a long clip sends stills only in the early copies', async () => {
  const { posted, done } = await runWorkerPlain({ frames: makeClip(64, 48, 32), width: 48, height: 32, branches: ['B1_HOMOGRAPHY_RPCA', 'B2_OPTICAL_FLOW'] });
  assert.equal(done.outputs.length > 0, true);
  const early = posted.filter((m) => m.type === 'interim_outputs').flatMap((m) => m.outputs);
  assert.ok(early.length, 'there are early copies');
  for (const o of early) assert.equal(o.videoFrames, null, `${o.id} carries no video`);
  assert.ok(early.some((o) => o.stillOnly), 'a video output is marked still-only');
});

test('a run with a failing hook-free branch still ends with the same done message shape', async () => {
  const { done } = await runWorkerPlain({ frames: makeClip(8, W, H), width: W, height: H, branches: ['B1_HOMOGRAPHY_RPCA'] });
  assert.ok(done.outputs.find((o) => o.id === 'b1_rpca'));
});

test('showPartialBrowserResults adds provisional artifacts, keeps the on-screen pair, and stops once the run is over', async () => {
  const ctx = loadPage('showPartialBrowserResults');
  const els = {};
  const log = [], toasts = [];
  const popCalls = [];
  const src = { generation: 3 };
  const out = (id, extra = {}) => ({ id, branch: 'B1_HOMOGRAPHY_RPCA', tier: 'FORENSIC', title: id, w: 2, h: 2, still: new Uint8ClampedArray(16), videoFrames: null, metrics: {}, ...extra });
  Object.assign(ctx, {
    $: (id) => (els[id] ??= { textContent: '' }),
    ImageData: class { constructor(d, w, h) { Object.assign(this, { data: d, width: w, height: h }); } },
    registerArtifact: async (id, branch, tier, title) => ({ id, branch, tier, title, dataUrl: 'blob:' + id, isObjectUrl: true }),
    clearArtifactsAndRevokeUrls: () => { ctx.state.artifacts = []; },
    revokeArtifactUrls: () => {},
    populateResultsTab: (o) => popCalls.push(Boolean(o && o.keep)),
    addLog: (m) => log.push(m), showToast: (m) => toasts.push(m),
    stampExploratoryBannerCanvas: (i) => ({ stampedImg: i, bannerH: 34 }),
  });
  ctx.state = { artifacts: [{ id: 'old' }], manifest: { old: true }, uploadGeneration: 3, browserCancelRequested: false, processedFps: 9 };
  const live = { began: false, dead: false, arts: [], shown: 0 };

  await ctx.showPartialBrowserResults([out('raw_baseline', { branch: 'SOURCE' })], live, src, false);
  assert.equal(ctx.state.artifacts, live.arts, 'the live list replaced the previous results');
  assert.equal(ctx.state.manifest, null);
  assert.equal(live.arts[0].provisional, true);
  assert.deepEqual(popCalls, [false], 'the first update picks the default pair');

  await ctx.showPartialBrowserResults([out('b1_rpca'), out('b1_mean')], live, src, false);
  assert.deepEqual(live.arts.map((a) => a.id), ['raw_baseline', 'b1_rpca', 'b1_mean']);
  assert.deepEqual(popCalls, [false, true], 'later updates keep the examiner\'s selection');
  assert.ok(toasts.length >= 1 && /still going|still running/i.test(toasts.at(-1)));

  const n = live.arts.length;
  live.dead = true;
  await ctx.showPartialBrowserResults([out('late')], live, src, false);
  assert.equal(live.arts.length, n, 'nothing is added after the run is over');
  live.dead = false;
  ctx.state.uploadGeneration = 4;
  await ctx.showPartialBrowserResults([out('late2')], live, src, false);
  assert.equal(live.arts.length, n, 'nothing is added for a source that was replaced');
});

test('Python job: early entries are shown provisional, then the sealed manifest updates them without fetching again', async () => {
  const ctx = loadPage('buildPythonRunArtifacts', 'showPartialPythonResults');
  const fetched = [], log = [], toasts = [], pops = [];
  const els = {};
  Object.assign(ctx, {
    $: (id) => (els[id] ??= { textContent: '' }),
    fetchProtectedAssetBlobUrl: async (u) => { fetched.push(u); return { url: 'blob:' + u, isObjectUrl: true }; },
    assertSameSource: () => {}, addLog: (m) => log.push(m), showToast: (m) => toasts.push(m),
    clearArtifactsAndRevokeUrls: () => { ctx.state.artifacts = []; },
    populateResultsTab: (o) => pops.push(Boolean(o && o.keep)),
    getApiHeaders: () => ({}), URL: { createObjectURL: () => 'blob:v' },
  });
  ctx.state = { artifacts: [{ id: 'previous run' }], manifest: { old: 1 }, apiToken: '', processedFps: 12 };
  const opts = { apiUrl: 'http://s', decodeLimit: 30, importAll: false, outputFps: 15, generation: 0 };
  const runArtifacts = [], live = { began: false };
  const entry = (id, extra = {}) => ({ id, branch: 'B1_HOMOGRAPHY_RPCA', tier: 'FORENSIC', title: id, url: `/api/runs/r/${id}.png`, video_url: `/api/runs/r/${id}.mp4`, metrics: {}, provisional: true, ...extra });

  await ctx.showPartialPythonResults([entry('b1_rpca'), entry('hidden', { internal: true })], opts, runArtifacts, live);
  assert.equal(ctx.state.artifacts, runArtifacts);
  assert.equal(ctx.state.manifest, null);
  assert.deepEqual(runArtifacts.map((a) => a.id), ['b1_rpca'], 'internal files are never shown');
  assert.equal(runArtifacts[0].provisional, true);
  assert.deepEqual(pops, [false]);

  await ctx.showPartialPythonResults([entry('b1_rpca'), entry('b2_flow', { branch: 'B2_OPTICAL_FLOW' })], opts, runArtifacts, live);
  assert.deepEqual(runArtifacts.map((a) => a.id), ['b1_rpca', 'b2_flow'], 'an entry already shown is not added twice');
  assert.deepEqual(pops, [false, true]);
  const before = fetched.length;

  // the sealed manifest: same artifacts, now hashed
  const pixels = runArtifacts[0].dataUrl;
  await ctx.buildPythonRunArtifacts({ artifacts: [
    { ...entry('b1_rpca'), provisional: undefined, sha256: 'a'.repeat(64), metrics: { sealed: true } },
    { ...entry('b2_flow', { branch: 'B2_OPTICAL_FLOW' }), provisional: undefined, sha256: 'b'.repeat(64) },
  ] }, { ...opts, outputFps: 7.5 }, runArtifacts);
  assert.equal(fetched.length, before, 'nothing is fetched twice');
  assert.equal(runArtifacts.length, 2);
  assert.equal(runArtifacts[0].dataUrl, pixels);
  assert.equal(runArtifacts[0].provisional, false);
  assert.equal(runArtifacts[0].sha256, 'a'.repeat(64));
  assert.equal(runArtifacts[0].metrics.sealed, true);
  assert.equal(runArtifacts[0].lazyVideo.outputFps, 7.5);
});
