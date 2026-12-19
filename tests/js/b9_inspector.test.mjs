import test from 'node:test';
import assert from 'node:assert/strict';
import { loadPage } from './harness.mjs';

// T5.4: B9 candidate table, coordinate mapping and the loupe lock.
const NAMES = ['B9_COLUMNS', 'b9Rows', 'b9PointToCanvas', 'findB9Artifact', 'renderB9Inspector', 'selectB9Candidate'];
const M = {
  candidate_count: 3, texture_rejected_count: 1, cap_reached: false,
  candidates: [
    { x: 10, y: 20, radius: 6, score: 30, z: 5, source_xy: [110.5, 220.25], texture_ratio: 2.1 },
    { x: 50, y: 60, radius: 9, score: 80, z: 9, source_xy: null, texture_ratio: 3.3 },
    { x: 5, y: 5, radius: 4, score: 55, z: 7, source_xy: [1, 2], texture_ratio: 2.8 },
  ],
  texture_rejected: [{ x: 70, y: 70, score: 99, z: 1.2 }],
};

class El {
  constructor(t) { this.tag = t; this.children = []; this.classes = new Set(); this.style = {}; this.listeners = {}; this.textContent = ''; this.className = ''; this.checked = false; this.value = ''; this.width = 0; this.height = 0; }
  get classList() { const s = this.classes; return { add: (c) => s.add(c), remove: (c) => s.delete(c), toggle: (c, on) => (on ? s.add(c) : s.delete(c)) }; }
  appendChild(c) { this.children.push(c); return c; }
  replaceChildren(...c) { this.children = c; }
  addEventListener(t, f) { this.listeners[t] = f; }
  all() { return [this, ...this.children.flatMap((c) => c.all())]; }
}

function setup(rejected = false) {
  const ctx = loadPage(...NAMES);
  const els = {};
  ctx.$ = (id) => (els[id] ??= new El(id));
  ctx.document = { createElement: (t) => new El(t) };
  els['chk-b9-show-rejected'] = Object.assign(new El('c'), { checked: rejected });
  ctx._offR = { width: 100, height: 80 };
  ctx.compareCanvas = { width: 200, height: 160 };
  ctx.state = { artifacts: [{ id: 'raw_baseline', bannerH: 0 }, { id: 'b9_lens_glint', bannerH: 0, metrics: M }], compareLeftIdx: 0, compareRightIdx: 0, loupeEnabled: false };
  ctx.getMaxComparatorFrames = () => 1;
  const calls = [];
  ctx.renderCompareWipe = () => calls.push('wipe'); ctx.renderCompareLoupe = () => calls.push('loupe'); ctx.showToast = (m) => calls.push('toast:' + m);
  return { ctx, els, calls };
}

test('rows sort by score descending by default and by any column on request, missing values last', () => {
  const { ctx } = setup();
  const sc = (o) => ctx.b9Rows(M, o).map((r) => r.score);
  assert.deepEqual([...sc({})], [80, 55, 30]);
  assert.deepEqual([...sc({ sortKey: 'x', sortDir: 1 })], [55, 30, 80]);
  const sx = ctx.b9Rows(M, { sortKey: 'sx', sortDir: -1 }).map((r) => r.sx);
  assert.deepEqual([...sx], [110.5, 1, null]);
  assert.deepEqual([...sc({ sortKey: 'nonsense' })], [80, 55, 30]);
});

test('suppressed peaks are listed only when asked for and are marked', () => {
  const { ctx } = setup();
  assert.equal(ctx.b9Rows(M, {}).length, 3);
  const withRej = ctx.b9Rows(M, { includeRejected: true });
  assert.equal(withRej.length, 4);
  assert.equal(withRej[0].suppressed, true);  // score 99 sorts first
  assert.equal(withRej[0].sx, null);
});

test('rectified pixels map onto the comparator body below the banner strip', () => {
  const { ctx } = setup();
  assert.deepEqual([...ctx.b9PointToCanvas(50, 40, 100, 80, 200, 160, 0)], [100, 80]);
  assert.deepEqual([...ctx.b9PointToCanvas(50, 40, 100, 80, 200, 126, 34)], [100, 34 + 63]);
});

test('the inspector is hidden without a B9 result and lists rows with a note when there is one', () => {
  const { ctx, els } = setup();
  ctx.state.artifacts = [{ id: 'raw_baseline' }];
  ctx.renderB9Inspector();
  assert.equal(els['b9-inspector'].classes.has('hidden'), true);
  ctx.state.artifacts.push({ id: 'b9_lens_glint', metrics: M });
  ctx.renderB9Inspector();
  assert.equal(els['b9-inspector'].classes.has('hidden'), false);
  const body = els['b9-table-body'];
  assert.equal(body.children.length, 3);
  assert.match(els['b9-inspector-note'].textContent, /3 candidate\(s\), 1 suppressed/);
  assert.equal(els['b9-table-head'].children[0].children.length, ctx.B9_COLUMNS.length);
});

test('clicking a row shows B9 on the right, locks the loupe at the mapped point and reports both coordinate systems', () => {
  const { ctx, els, calls } = setup();
  const row = ctx.b9Rows(M, {})[0];  // score 80 at (50,60), no source coordinates
  ctx.selectB9Candidate(row);
  assert.equal(ctx.state.compareRightIdx, 1);
  assert.equal(els['compare-right-select'].value, '1');
  assert.deepEqual([...ctx.state.compareLoupeLock.canvasXY], [100, 120]);
  assert.equal(ctx.state.loupeEnabled, true);
  assert.equal(els['chk-loupe'].checked, true);
  assert.match(els['b9-inspector-note'].textContent, /rectified \(50, 60\).*source coordinates unavailable/);
  const row2 = ctx.b9Rows(M, {})[1];  // (5,5) with source [1,2]
  ctx.selectB9Candidate(row2);
  assert.match(els['b9-inspector-note'].textContent, /source \(1, 2\)/);
  assert.ok(calls.includes('loupe'));
});

test('an undecoded B9 frame does not lock anything', () => {
  const { ctx, calls } = setup();
  ctx._offR = { width: 0, height: 0 };
  ctx.selectB9Candidate(ctx.b9Rows(M, {})[0]);
  assert.equal(ctx.state.compareLoupeLock, undefined);
  assert.ok(calls.some((c) => c.startsWith('toast:')));
});
