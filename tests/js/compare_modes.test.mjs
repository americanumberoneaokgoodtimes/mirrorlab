import test from 'node:test';
import assert from 'node:assert/strict';
import { loadPage } from './harness.mjs';

// T6.4: blink timing, quad cell choice, fitting, and the mode/hold behaviour of the comparator.
const P = loadPage('QUAD_PREFERRED_IDS', 'COMPARE_MODES', 'quadDefaultIndices', 'blinkPhaseAt', 'fitRect');

test('quad defaults: raw, low-rank, ghost-cancelled, glint, then fill from the rest, then empty', () => {
  const arts = (ids) => ids.map((id) => ({ id }));
  assert.deepEqual(Array.from(P.quadDefaultIndices(arts(['b9_lens_glint', 'raw_baseline', 'b2', 'b1_rpca', 'b8_ghost_deconv']))), [1, 3, 4, 0]);
  assert.deepEqual(Array.from(P.quadDefaultIndices(arts(['raw_baseline', 'b1_rpca', 'b7']))), [0, 1, 2, null]);
  assert.deepEqual(Array.from(P.quadDefaultIndices(arts(['x', 'y', 'raw_baseline', 'z', 'w']))), [2, 0, 1, 3]);
  assert.deepEqual(Array.from(P.quadDefaultIndices([])), [null, null, null, null]);
});

test('blink phase alternates once per half period of the chosen rate', () => {
  // 2 Hz: a full cycle is 500 ms, so the phase flips every 250 ms.
  assert.deepEqual([0, 249, 250, 499, 500, 750].map((t) => P.blinkPhaseAt(t, 2)), [0, 0, 1, 1, 0, 1]);
  assert.deepEqual([0, 499, 500, 999, 1000].map((t) => P.blinkPhaseAt(t, 1)), [0, 0, 1, 1, 0]);
  assert.deepEqual([0, 124, 125, 250].map((t) => P.blinkPhaseAt(t, 4)), [0, 0, 1, 0]);
  assert.equal(P.blinkPhaseAt(300, 0), P.blinkPhaseAt(300, 0.1), 'a zero rate is treated as the slowest allowed');
});

test('fitRect letterboxes inside the cell and keeps the aspect ratio', () => {
  assert.deepEqual({ ...P.fitRect(200, 100, 10, 20, 100, 100) }, { x: 10, y: 45, w: 100, h: 50 });
  assert.deepEqual({ ...P.fitRect(100, 200, 0, 0, 100, 100) }, { x: 25, y: 0, w: 50, h: 100 });
  assert.deepEqual({ ...P.fitRect(100, 100, 5, 5, 100, 100) }, { x: 5, y: 5, w: 100, h: 100 });
});

// Behaviour of renderCompareWipe / setCompareViewMode with the canvas layer replaced.
function modeCtx() {
  const ctx = loadPage('COMPARE_MODES', 'QUAD_PREFERRED_IDS', 'quadDefaultIndices', 'blinkPhaseAt', 'fitRect', 'compareActiveArtifacts', 'getMaxComparatorFrames', 'renderCompareWipe', 'setCompareViewMode', 'OVERLAY_BLENDS', 'overlayOpts', 'overlayLabel', 'updateCompareModeUi', 'populateQuadPickers', 'blinkState');
  const els = {};
  const el = (id) => (els[id] ??= { id, value: '2', textContent: '', style: {}, disabled: false, attrs: {}, options: [], classList: { set: new Set(['hidden']), add(c) { this.set.add(c); }, remove(c) { this.set.delete(c); }, toggle(c, on) { on ? this.set.add(c) : this.set.delete(c); } }, setAttribute(k, v) { this.attrs[k] = v; }, add(o) { this.options.push(o); }, set innerHTML(v) { this.options = []; } });
  const calls = [];
  const timers = [];
  Object.assign(ctx, {
    videoPlayback: { active: false },
    $: el,
    Option: function (t, v) { this.text = t; this.value = v; },
    compareCanvas: { style: {}, width: 10, height: 10, getContext: () => ({}) },
    _offL: {}, _offR: {}, _offQuad: [{}, {}, {}, {}],
    paintCompareFrame: (t, l, r, a, b, f, wipe, opts) => { calls.push(['pair', wipe, opts ? opts.decor : true]); return true; },
    paintQuadFrame: (t, offs, arts) => { calls.push(['quad', arts.map((a) => (a ? a.id : null))]); return true; },
    refreshCompareFrames: () => calls.push(['refresh']),
    renderCompareLoupe: () => {}, drawRulerOverlay: () => {}, drawAnnotationOverlay: () => {}, formatSec: () => '0s', addLog: () => {},
    setInterval: (fn, ms) => { timers.push({ fn, ms }); return timers.length; }, clearInterval: () => {},
    Date: { now: () => 0 },
  });
  ctx.state = { artifacts: [{ id: 'raw_baseline', title: 'Raw' }, { id: 'b1_rpca', title: 'Low' }, { id: 'b8_ghost_deconv', title: 'Ghost', videoFrames: [1, 2, 3] }], compareLeftIdx: 0, compareRightIdx: 1, wipeRatio: 0.5, resFrameIdx: 0, compareViewMode: 'wipe', blinkHold: false, quadIdx: [null, null, null, null], frameTimes: [0], trimStartIdx: 0, processedFps: 10, fps: 10, compareLoupeLock: 'x', ruler: { on: false }, annot: { on: false }, annotations: [] };
  return { ctx, calls, els, timers };
}

test('wipe draws the divider; holding B shows the right stream whole, without a divider', () => {
  const { ctx, calls } = modeCtx();
  ctx.renderCompareWipe();
  assert.deepEqual(calls.at(-1), ['pair', 0.5, true]);
  ctx.state.blinkHold = true;
  ctx.renderCompareWipe();
  assert.deepEqual(calls.at(-1), ['pair', 0, false], 'wipe 0 = right stream only, no decoration');
});

test('blink shows left in phase 0 and right in phase 1, never a divider', () => {
  const { ctx, calls, timers } = modeCtx();
  ctx.setCompareViewMode('blink');
  assert.equal(timers.length, 1, 'a timer drives the blink');
  assert.equal(ctx.state.compareLoupeLock, null);
  ctx.renderCompareWipe();
  assert.deepEqual(calls.at(-1), ['pair', 1, false]);
});

test('quad draws the four chosen artifacts and counts frames over all of them', () => {
  const { ctx, calls, els } = modeCtx();
  ctx.setCompareViewMode('quad');
  assert.deepEqual(Array.from(ctx.state.quadIdx), [0, 1, 2, null]);
  assert.equal(els['compare-left-select'].disabled, true);
  assert.equal(els['quad-pickers'].classList.set.has('hidden'), false);
  ctx.renderCompareWipe();
  assert.deepEqual(Array.from(calls.at(-1)[1]), ['raw_baseline', 'b1_rpca', 'b8_ghost_deconv', null]);
  assert.equal(ctx.getMaxComparatorFrames(), 3, 'the ghost clip is only in the quad, not in the wipe pair');
  ctx.setCompareViewMode('wipe');
  assert.equal(ctx.getMaxComparatorFrames(), 1);
  assert.equal(els['compare-left-select'].disabled, false);
});

test('an unknown mode is ignored', () => {
  const { ctx } = modeCtx();
  ctx.setCompareViewMode('sideways');
  assert.equal(ctx.state.compareViewMode, 'wipe');
});

test('overlay mode draws B over A with the chosen blend and opacity; holding B still shows B alone', () => {
  const { ctx, calls, els } = modeCtx();
  const seen = [];
  ctx.paintCompareFrame = (t, l, r, a, b, f, wipe, opts) => { seen.push(opts); calls.push(['pair', wipe, opts ? opts.decor : true]); return true; };
  ctx.state.overlayBlend = 'difference';
  ctx.state.overlayAlpha = 0.25;
  ctx.setCompareViewMode('overlay');
  assert.equal(els['overlay-controls'].classList.set.has('hidden'), false, 'blend and opacity controls are shown');
  assert.equal(els['compare-left-select'].disabled, false, 'both streams are still chosen with the A and B selects');
  ctx.renderCompareWipe();
  assert.equal(seen.at(-1).overlay.blend, 'difference');
  assert.equal(seen.at(-1).overlay.alpha, 0.25);
  ctx.state.blinkHold = true;
  ctx.renderCompareWipe();
  assert.equal(seen.at(-1).overlay, undefined, 'the hold-B key flips to the right stream whole');
  ctx.setCompareViewMode('wipe');
  assert.equal(els['overlay-controls'].classList.set.has('hidden'), true);
});

test('overlay opacity is clamped and every canvas blend operation is offered once', () => {
  const { ctx } = modeCtx();
  ctx.state.overlayAlpha = 7; assert.equal(ctx.overlayOpts().alpha, 1);
  ctx.state.overlayAlpha = -1; assert.equal(ctx.overlayOpts().alpha, 0);
  ctx.state.overlayAlpha = NaN; assert.equal(ctx.overlayOpts().alpha, 0.5);
  const ops = Array.from(ctx.OVERLAY_BLENDS, (b) => b[0]);
  assert.equal(new Set(ops).size, ops.length);
  for (const need of ['source-over', 'multiply', 'screen', 'overlay', 'difference', 'soft-light', 'hard-light', 'darken', 'lighten', 'luminosity']) assert.ok(ops.includes(need), need);
  assert.equal(ctx.overlayLabel({ blend: 'multiply', alpha: 0.5 }), 'Multiply 50%');
});

test('paintCompareFrame in overlay mode draws A plainly, then B with the blend operation and opacity set', () => {
  const ctx = loadPage('OVERLAY_BLENDS', 'overlayOpts', 'overlayLabel', 'paintCompareFrame');
  const log = [];
  const g = {
    _op: 'source-over', _a: 1,
    get globalCompositeOperation() { return this._op; }, set globalCompositeOperation(v) { this._op = v; },
    get globalAlpha() { return this._a; }, set globalAlpha(v) { this._a = v; },
    fillRect() {}, save() {}, restore() {}, beginPath() {}, rect() {}, clip() {}, fillText() {}, measureText: () => ({ width: 50 }),
    drawImage(img) { log.push([img.name, this._op, this._a]); },
  };
  const target = { width: 0, height: 0, getContext: () => g };
  Object.assign(ctx, { drawArtifactFrameToOffscreen: () => true });
  const L = { name: 'A', width: 40, height: 20 }, R = { name: 'B', width: 40, height: 20 };
  const ok = ctx.paintCompareFrame(target, L, R, { title: 'one', bannerH: 0 }, { title: 'two', bannerH: 0 }, 0, 0, { decor: false, overlay: { blend: 'multiply', alpha: 0.4 } });
  assert.equal(ok, true);
  assert.deepEqual(log, [['A', 'source-over', 1], ['B', 'multiply', 0.4]]);
  assert.deepEqual([target.width, target.height], [40, 20]);
});
