import test from 'node:test';
import assert from 'node:assert/strict';
import { loadPage } from './harness.mjs';

// T5.5: bursts of ROI/trim changes run the pre-analysis once; a verified ghost offset can be copied into B8.
function setup() {
  const ctx = loadPage('PRE_ANALYSIS_DEBOUNCE_MS', 'scheduleBrowserPreAnalysis', 'B8_SLIDER_LIMIT', 'ghostApplySuggestion', 'applyGhostSuggestionToB8', 'setGhostReadout', 'formatGhostReadout');
  const timers = [];
  let now = 0;
  ctx.setTimeout = (f, ms) => { const t = { f, at: now + ms, live: true }; timers.push(t); return t; };
  ctx.clearTimeout = (t) => { if (t) t.live = false; };
  const advance = (ms) => { now += ms; for (const t of timers) if (t.live && t.at <= now) { t.live = false; t.f(); } };
  const calls = [];
  ctx.runBrowserPreAnalysis = () => calls.push('full');
  ctx.updateRoiHistogramHud = () => calls.push('hud');
  const els = {};
  const el = (id) => (els[id] = { textContent: '', title: '', value: '', events: [], classes: new Set(),
    classList: { toggle: (c, on) => (on ? els[id].classes.add(c) : els[id].classes.delete(c)), add: (c) => els[id].classes.add(c) },
    dispatchEvent(e) { this.events.push(e.type); } });
  ['meta-ghosting', 'btn-apply-ghost-b8', 'param-b8-dx', 'param-b8-dy'].forEach(el);
  ctx.$ = (id) => els[id];
  ctx.Event = class { constructor(type) { this.type = type; } };
  const logs = [], toasts = [];
  ctx.addLog = (m) => logs.push(m); ctx.showToast = (m) => toasts.push(m);
  ctx.state = { engineMode: 'browser' };
  return { ctx, advance, calls, els, logs, toasts };
}

test('a burst of changes runs the pre-analysis once, 300 ms after the last one', () => {
  const { ctx, advance, calls } = setup();
  for (let i = 0; i < 20; i++) { ctx.scheduleBrowserPreAnalysis(); advance(50); }
  assert.deepEqual(calls, [], 'nothing while changes keep coming (50 ms apart)');
  advance(249); assert.deepEqual(calls, []);  // 50 ms of the 300 already passed inside the loop
  advance(1);   assert.deepEqual(calls, ['full']);
  advance(1000); assert.deepEqual(calls, ['full']);
});

test('in Python mode only the cheap histogram HUD refreshes', () => {
  const { ctx, advance, calls } = setup();
  ctx.state.engineMode = 'python';
  ctx.scheduleBrowserPreAnalysis(); advance(300);
  assert.deepEqual(calls, ['hud']);
});

test('only a detected, resolved, non-zero ghost is offered, clamped to the slider range', () => {
  const { ctx } = setup();
  const sug = (g) => ctx.ghostApplySuggestion(g);
  assert.equal(sug(null), null);
  assert.equal(sug({ detected: false }), null);
  assert.equal(sug({ detected: true, dx: 5, dy: 3, direction_ambiguous: true }), null);
  assert.equal(sug({ detected: true, dx: 0, dy: 0 }), null);
  assert.deepEqual({ ...sug({ detected: true, dx: 5.4, dy: -3 }) }, { dx: 5, dy: -3, clamped: false });
  assert.deepEqual({ ...sug({ detected: true, dx: 80, dy: -3 }) }, { dx: 48, dy: -3, clamped: true });
});

test('the readout shows the button only for an applicable ghost, and clicking fills both sliders', () => {
  const { ctx, els, logs } = setup();
  ctx.setGhostReadout({ detected: true, dx: 7, dy: -2, confidence: 0.9, direction_ambiguous: false }, '1.00');
  assert.equal(els['btn-apply-ghost-b8'].classes.has('hidden'), false);
  assert.equal(els['btn-apply-ghost-b8'].textContent, 'Apply Δ7,-2 to B8');
  ctx.applyGhostSuggestionToB8();
  assert.equal(els['param-b8-dx'].value, '7');
  assert.equal(els['param-b8-dy'].value, '-2');
  assert.deepEqual(els['param-b8-dx'].events, ['input']);
  assert.match(logs[0], /\(7, -2\)/);
  ctx.setGhostReadout({ detected: false, reason: 'none' }, '1.00');
  assert.equal(els['btn-apply-ghost-b8'].classes.has('hidden'), true);
  els['param-b8-dx'].value = 'keep';
  ctx.applyGhostSuggestionToB8();
  assert.equal(els['param-b8-dx'].value, 'keep', 'nothing applied without a suggestion');
});
