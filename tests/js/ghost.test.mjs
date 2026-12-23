import test from 'node:test';
import assert from 'node:assert/strict';
import { loadPage, loadWorker } from './harness.mjs';
import { CASES, NO_GHOST, TRUE_OFFSET, caseGray, checksum, toRgba, W, H } from './ghost_fixture.mjs';

// Identical fixtures to tests/test_ghost.py (same formula; the Python test compares the checksums).
const worker = loadWorker();
const clip = (name) => toRgba(caseGray(name));
const est = (name, mask = null) => {
  const details = {};
  const r = worker.estimateGhost(clip(name), W, H, mask, details);
  return { r: r && JSON.parse(JSON.stringify(r)), details: JSON.parse(JSON.stringify(details)) };
};

test('fixture checksums match the Python formula', () => {
  // values printed by tests/ghost_fixture.py (checksum of the 8 gray frames)
  const expected = {
    plain: 9281548323,
    ghost_12_6: 9288196926,
    ghost_m12_6: 9263446700,
    ghost_18_0: 9294885634,
    blur2_plain: 9290795171,
    blur3_plain: 9295494219,
    blur2_ghost_12_6: 9297970697,
    blur3_ghost_12_6: 9302890432,
    double_10_5: 9281309476,
    edges_1: 10074822709,
    edges_2: 10029792173,
    edges_3: 9774965809,
    edges_3_b1: 9775285278,
    edges_2_b2: 10030683561,
    edges_3_noise: 9775136329,
    lattice_8: 8130707459,
    lattice_12: 8130462669,
    lattice_16: 8130757899,
    window: 12772688442,
    edges_ghost_12_6: 10070519280,
    edges_ghost_m12_6: 10033846423,
    mild_lattice_ghost_12_6: 7865594291,
    lattice_16_ghost_12_6: 8130554954
  };
  for (const name of Object.keys(CASES)) assert.equal(checksum(caseGray(name)), expected[name], name);
});

for (const [name, dx, dy] of [['ghost_12_6', 12, 6], ['ghost_m12_6', -12, 6], ['ghost_18_0', 18, 0]]) {
  test(`textured ghost ${name} gives the exact signed offset`, () => {
    const { r } = est(name);
    assert.ok(r, 'a ghost is detected');
    assert.deepEqual([r.dx, r.dy, r.direction_ambiguous], [dx, dy, false]);
    assert.ok(r.confidence > 0 && r.confidence < 1);
  });
}

for (const name of NO_GHOST) {
  test(`${name} (no ghost) gives null with a reason`, () => {
    const { r, details } = est(name);
    assert.equal(r, null);
    assert.ok(['no_peak', 'no_local_maximum', 'ambiguous_weak', 'competing_peaks', 'periodic_structure'].includes(details.reason), details.reason);
  });
}

for (const name of ['blur2_ghost_12_6', 'blur3_ghost_12_6']) {
  test(`blurred scene with a real ghost (${name}) is detected`, () => {
    const { r } = est(name);
    assert.ok(r);
    assert.deepEqual([r.dx, r.dy, r.direction_ambiguous], [12, 6, false]);
  });
}

test('a symmetric double ghost is direction_ambiguous and lists both candidates', () => {
  const { r } = est('double_10_5');
  assert.ok(r);
  assert.equal(r.direction_ambiguous, true);
  assert.deepEqual(r.candidates.map((c) => [c.dx, c.dy]).sort(), [[-10, -5], [10, 5]]);
});

test('a single frame, flat frames and tiny frames', () => {
  const one = worker.estimateGhost(clip('ghost_m12_6')[3], W, H, null, {});
  assert.deepEqual([one.dx, one.dy, one.frames_used], [-12, 6, 1]);
  const d = {};
  const flat = new Uint8ClampedArray(W * H * 4).fill(90);
  assert.equal(worker.estimateGhost([flat, flat], W, H, null, d), null);
  assert.equal(d.reason, 'flat_frames');
  assert.equal(worker.estimateGhost([new Uint8ClampedArray(30 * 30 * 4)], 30, 30, null, d), null);
  assert.equal(d.reason, 'frame_too_small');
});

test('a mask restricts the analysed region', () => {
  const mask = new Uint8Array(W * H);
  for (let y = 20; y < 220; y++) for (let x = 20; x < 300; x++) mask[y * W + x] = 1;
  const { r } = est('ghost_12_6', mask);
  assert.deepEqual([r.dx, r.dy], [12, 6]);
  const tiny = new Uint8Array(W * H);
  for (let y = 0; y < 10; y++) for (let x = 0; x < 10; x++) tiny[y * W + x] = 1;
  const d = {};
  assert.equal(worker.estimateGhost(clip('ghost_12_6'), W, H, tiny, d), null);
  assert.equal(d.reason, 'mask_too_small');
});

test('the ghost readout shows offset, confidence, ambiguity and the no-evidence case', () => {
  const page = loadPage('formatGhostReadout');
  const f = page.formatGhostReadout;
  assert.equal(f(null, '1.02'), 'Checking… · R/B 1.02');
  
  assert.match(f({ detected: false, reason: 'ambiguous_weak' }, '1.02'), /weak, direction unresolved/);
  assert.match(f({ detected: false, reason: 'no_peak' }, '1.02'), /faint or soft ghost can go undetected/);
  assert.match(f({ detected: false, reason: 'periodic_structure' }, '1.02'), /periodic or hard-edged structure/);
  assert.equal(f({ detected: true, dx: -12, dy: 6, confidence: 0.76, direction_ambiguous: false }, '1.02'), 'Ghost Δ-12,6px · conf 0.76 · R/B 1.02');
  const amb = f({ detected: true, dx: 24, dy: 0, confidence: null, direction_ambiguous: true }, '1.02');
  assert.equal(amb, 'Possible ghost or periodic structure ±(24,0)px; not applied · R/B 1.02');
  assert.ok(!/conf/.test(amb) && !/1\.00/.test(amb), 'no confidence is shown for an ambiguous result');
});

// ---- the browser B8 branch end to end (B1 first, as in the page) ----------------------------------
async function runB8(name, extra = {}) {
  const w = loadWorker();
  const msgs = [];
  w.self.postMessage = (m) => msgs.push(m);
  w.postMessage = w.self.postMessage;
  const f0 = clip(name)[0];
  const frames = [0, 1, 2, 3].map(() => new Uint8ClampedArray(f0)); // static scene: stabilisation is trivial
  const q = [[0, 0], [W - 1, 0], [W - 1, H - 1], [0, H - 1]];
  const params = { b1_frames: 0, frame_step: 1, sampling_mode: 'step', b8_alpha: 0.22, b8_dx: 0, b8_dy: 0, ...extra };
  await w.self.onmessage({ data: { width: W, height: H, q, rectW: W, rectH: H, refInsetMask: null,
    branches: ['B1_HOMOGRAPHY_RPCA', 'B8_GHOST_DECONV'], params, rangeLabel: 'test', frames } });
  const err = msgs.find((m) => m.type === 'error');
  assert.equal(err, undefined, err && err.error);
  const done = msgs.find((m) => m.type === 'done');
  return {
    b8: done.outputs.find((o) => o.branch === 'B8_GHOST_DECONV'),
    skips: JSON.parse(JSON.stringify(done.branchSkips)),
    logs: msgs.filter((m) => m.type === 'log').map((m) => m.message),
  };
}

test('browser B8 automatic: signed offset, evidence and the measured level change', async () => {
  const { b8, skips } = await runB8('ghost_m12_6');
  assert.deepEqual(skips, []);
  const m = b8.metrics;
  assert.deepEqual([m.dx, m.dy, m.source, m.auto_detected], [-12, 6, 'automatic', true]);
  assert.ok(m.confidence > 0 && m.confidence < 1);
  // alpha is the measured amplitude ("Auto alpha"), and the level drops by about a / (1 + a)
  assert.equal(m.alpha_source, 'estimated');
  assert.equal(m.alpha, m.estimate.alpha_est);
  assert.ok(Math.abs(m.mean_level_change + m.alpha / (1 + m.alpha)) < 0.06, m.mean_level_change);
  assert.equal(m.engine, 'browser');
});

test('browser B8 with no evidence writes nothing and records why', async () => {
  const { b8, skips, logs } = await runB8('blur2_plain');
  assert.equal(b8, undefined);
  assert.equal(skips.length, 1);
  assert.deepEqual([skips[0].branch, skips[0].auto_detected, skips[0].source], ['B8_GHOST_DECONV', false, 'automatic']);
  assert.ok(skips[0].reason && skips[0].reason_text);
  assert.ok(logs.some((l) => l.includes('no output')));
});

test('browser B8 ambiguous direction: no output, both candidates; a manual offset still applies', async () => {
  const amb = await runB8('double_10_5');
  assert.equal(amb.b8, undefined);
  assert.equal(amb.skips[0].reason, 'direction_ambiguous');
  assert.deepEqual(amb.skips[0].candidates.map((c) => [c.dx, c.dy]).sort(), [[-10, -5], [10, 5]]);
  const man = await runB8('double_10_5', { b8_dx: 10, b8_dy: 5 });
  assert.deepEqual([man.b8.metrics.source, man.b8.metrics.auto_detected, man.b8.metrics.confidence], ['manual', false, null]);
});

test('edge, lattice and window scenes without a ghost: zero false detections', () => {
  const hostile = NO_GHOST.filter((k) => /^(edges|lattice|window)/.test(k));
  assert.ok(hostile.length >= 10);
  const wrong = NO_GHOST.filter((k) => est(k).r !== null);
  assert.deepEqual(wrong, []);
});

for (const name of ['edges_ghost_12_6', 'edges_ghost_m12_6', 'mild_lattice_ghost_12_6', 'lattice_16_ghost_12_6']) {
  test(`a real ghost on a hostile scene (${name}) is null or exact, never another offset`, () => {
    const { r, details } = est(name);
    if (r === null) { assert.ok(details.reason); return; }
    const [dx, dy] = TRUE_OFFSET[name];
    assert.ok((r.dx === dx && r.dy === dy) || (r.direction_ambiguous && r.candidates.some((c) => c.dx === dx && c.dy === dy)));
  });
}

test('an ambiguous result has no confidence; an applied one records its residual', () => {
  assert.equal(est('double_10_5').r.confidence, null);
  const ok = est('ghost_12_6').r;
  assert.ok(Math.abs(ok.residual) <= 0.1 * ok.peak);
});

test('browser B8 on a lattice writes nothing and the log says a faint ghost can go undetected', async () => {
  const { b8, skips, logs } = await runB8('lattice_8');
  assert.equal(b8, undefined);
  assert.deepEqual([skips[0].auto_detected, skips[0].source], [false, 'automatic']);
  assert.ok(logs.some((l) => l.includes('faint or soft ghost can go undetected')));
});

// Audit 2026-12-23: the ring is sized from the frame width, not from the 640 px analysed crop.
test('a 40 px ghost on a 1280x720 frame is found (the ring reaches 48 px)', async () => {
  const { frame, toRgba } = await import('./ghost_fixture.mjs');
  const grays = Array.from({ length: 8 }, (_, t) => frame(t, [[40, 10, 35]], 0, 1280, 720));
  const details = {};
  const r = worker.estimateGhost(toRgba(grays), 1280, 720, null, details);
  assert.ok(r, JSON.stringify(details));
  assert.deepEqual([Math.abs(r.dx), Math.abs(r.dy)], [40, 10]);
});
