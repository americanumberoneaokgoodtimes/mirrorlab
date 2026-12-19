import test from 'node:test';
import assert from 'node:assert/strict';
import { loadPage } from './harness.mjs';

// T4.8: the side-by-side composite composes frames on read instead of building every 2w x h frame up front.
function setup() {
  const ctx = loadPage('COMPOSITE_CACHE_FRAMES', 'buildSideBySideVideoFrames');
  let composed = 0;
  const mkCanvas = () => {
    const c = { width: 0, height: 0, px: null };
    c.getContext = () => c.cx ||= {
      putImageData(img) { c.px = img; },
      drawImage(src, x) { c.drawn = (c.drawn || []).concat([[src.px?.tag, x]]); },
      getImageData(_x, _y, w, h) { composed++; const tag = c.drawn.map((d) => d.join('@')).join('|'); c.drawn = []; return { width: w, height: h, data: new Uint8ClampedArray(w * h * 4), tag }; },
    };
    return c;
  };
  ctx.document = { createElement: mkCanvas };
  const frames = (tag, n, w = 4, h = 3) => Array.from({ length: n }, (_, i) => ({ width: w, height: h, tag: `${tag}${i}`, data: new Uint8ClampedArray(w * h * 4) }));
  return { ctx, frames, composed: () => composed };
}

test('building the composite composes nothing until a frame is read', () => {
  const { ctx, frames, composed } = setup();
  const v = ctx.buildSideBySideVideoFrames(frames('L', 200), frames('R', 200));
  assert.equal(v.length, 200);
  assert.equal(composed(), 0);
});

test('reading a frame gives a 2w x h frame built from the matching left and right frames', () => {
  const { ctx, frames } = setup();
  const v = ctx.buildSideBySideVideoFrames(frames('L', 10), frames('R', 10));
  const f = v[7];
  assert.deepEqual([f.width, f.height], [8, 3]);
  assert.equal(f.tag, 'L7@0|R7@4');
});

test('a shorter clip is held on its last frame, as before', () => {
  const { ctx, frames } = setup();
  const v = ctx.buildSideBySideVideoFrames(frames('L', 3), frames('R', 8));
  assert.equal(v.length, 8);
  assert.equal(v[7].tag, 'L2@0|R7@4');
});

test('only a few composed frames are kept, and re-reading a recent one does not compose again', () => {
  const { ctx, frames, composed } = setup();
  const v = ctx.buildSideBySideVideoFrames(frames('L', 100), frames('R', 100));
  for (let i = 0; i < 100; i++) void v[i];
  assert.equal(composed(), 100);
  void v[99]; void v[98];
  assert.equal(composed(), 100, 'recent frames come from the cache');
  void v[0];
  assert.equal(composed(), 101, 'old frames are recomposed, not stored');
});

test('it behaves as an array for the page code: length, index, iteration, map, Array.isArray', () => {
  const { ctx, frames } = setup();
  const v = ctx.buildSideBySideVideoFrames(frames('L', 5), frames('R', 5));
  assert.equal(Array.isArray(v), true);
  assert.equal(v.isVirtualComposite, true);
  assert.equal([...v].length, 5);
  assert.deepEqual(Array.from(v.map((f) => f.tag.split('|')[0])), ['L0@0', 'L1@0', 'L2@0', 'L3@0', 'L4@0']);
  assert.equal(v[Math.floor(v.length / 2)].tag, 'L2@0|R2@4');
  assert.equal(v[5], undefined);
});
