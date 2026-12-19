import test from 'node:test';
import assert from 'node:assert/strict';
import { loadPage } from './harness.mjs';

// T4.2: the stage loupe copies a 24x24 patch into one reusable canvas; it never allocates a frame-sized canvas.
function setup() {
  const ctx = loadPage('LOUPE_PATCH', '_loupePatch', 'loupePatchSurface', 'renderStageLoupe');
  const created = [];
  const drawn = [];
  const mkCtx = (c) => ({
    imageSmoothingEnabled: true, fillStyle: '', strokeStyle: '', lineWidth: 1,
    fillRect() {}, strokeRect() {},
    createImageData: (w, h) => ({ data: new Uint8ClampedArray(w * h * 4), width: w, height: h }),
    putImageData(img) { c.lastPut = Uint8ClampedArray.from(img.data); },
    drawImage(...a) { drawn.push({ from: a[0], args: a.slice(1) }); },
  });
  ctx.document = { createElement: (t) => { const c = { tag: t, width: 0, height: 0 }; c.getContext = () => (c.cx ||= mkCtx(c)); created.push(c); return c; } };
  const els = {};
  const big = { width: 96, height: 96 }; big.getContext = () => (big.cx ||= mkCtx(big));
  const text = {};
  ctx.$ = (id) => id === 'stage-loupe-canvas' ? big : (els[id] ||= { classList: { add() {}, remove() {} }, set textContent(v) { text[id] = v; } });
  const W = 40, H = 30;
  const frame = { width: W, height: H, data: new Uint8ClampedArray(W * H * 4) };
  for (let i = 0; i < W * H; i++) { frame.data[i * 4] = i % 256; frame.data[i * 4 + 1] = 10; frame.data[i * 4 + 2] = 20; frame.data[i * 4 + 3] = 255; }
  ctx.state = { loupeEnabled: true, stagePointer: [20, 15], frames: [frame], currentFrameIdx: 0 };
  return { ctx, created, drawn, frame, text, W, H };
}

test('moving the pointer allocates no canvas after the first, and never a frame-sized one', () => {
  const { ctx, created, frame } = setup();
  ctx.renderStageLoupe();
  assert.equal(created.length, 1);
  assert.deepEqual([created[0].width, created[0].height], [24, 24]);
  for (let i = 0; i < 50; i++) { ctx.state.stagePointer = [3 + i * 0.7, 5 + i * 0.4]; ctx.renderStageLoupe(); }
  assert.equal(created.length, 1, 'the patch canvas is reused');
  assert.ok(created.every((c) => !(c.width === frame.width && c.height === frame.height)));
});

test('the patch holds the 24x24 pixels around the pointer, scaled onto the loupe canvas', () => {
  const { ctx, drawn, created, frame, W } = setup();
  ctx.renderStageLoupe();
  const patch = created[0].lastPut;
  // pointer (20,15): patch pixel (0,0) is frame (8,3), patch pixel (23,23) is frame (31,26)
  const at = (px, py) => patch[(py * 24 + px) * 4];
  assert.equal(at(0, 0), (3 * W + 8) % 256);
  assert.equal(at(23, 23), (26 * W + 31) % 256);
  assert.equal(patch[3], 255);
  const d = drawn.at(-1);
  assert.equal(d.from, created[0]);
  assert.deepEqual(d.args, [0, 0, 24, 24, 0, 0, 96, 96]);
});

test('a patch hanging over the frame edge is transparent there', () => {
  const { ctx, created } = setup();
  ctx.state.stagePointer = [0, 0];
  ctx.renderStageLoupe();
  const patch = created[0].lastPut;
  assert.equal(patch[3], 0);                              // patch (0,0) is frame (-12,-12): outside
  assert.equal(patch[(12 * 24 + 12) * 4 + 3], 255);       // patch (12,12) is frame (0,0): inside
});

test('the readout still reports the pixel under the pointer', () => {
  const { ctx, text } = setup();
  ctx.renderStageLoupe();
  assert.match(text['stage-loupe-xy'], /XY: 20, 15/);
  assert.match(text['stage-loupe-rgb'], /RGB: \d+, 10, 20/);
});
