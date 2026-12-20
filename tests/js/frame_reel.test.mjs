// Result videos are held compressed and decoded on demand: the comparator must never show a wrong frame for it.
import test from 'node:test';
import assert from 'node:assert/strict';
import { loadPage } from './harness.mjs';

const tick = () => new Promise((r) => setImmediate(r));
const frameOf = (blob) => ({ tag: blob, width: 4, height: 4 });

function reelPage(...names) {
  return loadPage('makeFrameReel', 'decodeFrameBlob', 'REEL_CACHE_FRAMES', ...names);
}

test('a reel decodes each frame once, wraps, and keeps only a few', async () => {
  const ctx = reelPage();
  let decodes = 0;
  const reel = ctx.makeFrameReel(30, 4, 4, async (i) => { decodes++; return frameOf(i); });
  assert.equal(reel.length, 30);
  assert.equal(reel.peek(3), null);
  const [a, b] = await Promise.all([reel.load(3), reel.load(3)]);
  assert.equal(a, b);
  assert.equal(decodes, 1, 'two requests in flight share one decode');
  assert.equal(reel.peek(33).tag, 3);
  for (let i = 0; i < 30; i++) await reel.load(i);
  assert.equal(reel.peek(29).tag, 29);
  assert.equal(reel.peek(0), null, 'old frames are dropped');
  let held = 0;
  for (let i = 0; i < 30; i++) if (reel.peek(i)) held++;
  assert.equal(held, ctx.REEL_CACHE_FRAMES);
});

test('a failed decode can be retried', async () => {
  const ctx = reelPage();
  let fail = true;
  const reel = ctx.makeFrameReel(1, 4, 4, async () => { if (fail) throw new Error('bad'); return frameOf(7); });
  await assert.rejects(reel.load(0), /bad/);
  fail = false;
  assert.equal((await reel.load(0)).tag, 7);
});

test('the comparator waits for both panes and then paints the frame asked for', async () => {
  const ctx = reelPage('renderCompareWipe', 'awaitReelFrames', 'compareActiveArtifacts');
  const gates = [];
  const slow = (b) => new Promise((resolve) => gates.push(() => resolve(frameOf(b))));
  const art = (id) => ({ id, videoFrames: ctx.makeFrameReel(4, 4, 4, (i) => slow(`${id}${i}`)) });
  const painted = [];
  Object.assign(ctx, {
    $: () => ({ value: '', textContent: '' }),
    compareCanvas: { getContext: () => ({}) }, _offL: {}, _offR: {}, _offQuad: [],
    _reelWait: null, videoPlayback: { active: false },
    paintCompareFrame: (t, l, r, a, b, idx) => { painted.push([a.videoFrames.peek(idx).tag, b.videoFrames.peek(idx).tag]); return true; },
    drawRulerOverlay() {}, drawAnnotationOverlay() {}, renderCompareLoupe() {}, updateRulerPanel() {},
    getMaxComparatorFrames: () => 4, formatSec: String, blinkState: { phase: 0 },
    state: { artifacts: [art('l'), art('r')], compareLeftIdx: 0, compareRightIdx: 1, compareViewMode: 'wipe', resFrameIdx: 1,
             wipeRatio: 0.5, frameTimes: [0], trimStartIdx: 0, processedFps: 15, fps: 15, ruler: { on: false } },
  });
  ctx.renderCompareWipe();
  assert.deepEqual(painted, [], 'nothing is painted until both frames are decoded');
  gates.shift()();
  await tick();
  assert.deepEqual(painted, []);
  gates.shift()();
  await tick(); await tick();
  assert.deepEqual(painted.map((p) => [...p]), [['l1', 'r1']]);
});

test('frames come from the server by number, and an older server falls back', async () => {
  const ctx = reelPage('serverFrameReel', 'ensureArtifactFrames', 'touchDecodedArtifact', 'MAX_DECODED_VIDEOS', '_decodedLru');
  const asked = [];
  Object.assign(ctx, {
    getApiHeaders: () => ({}),
    fetch: async (url) => { asked.push(url); return { ok: true, json: async () => ({ count: 500, width: 1612, height: 908, fps: 15 }), blob: async () => url }; },
  });
  ctx.decodeFrameBlob = async (blob) => ({ tag: blob });
  const reel = await ctx.serverFrameReel({ url: 'http://h:8000/api/runs/R1/02_jobs/j/branches/b1 x.mp4', maxW: 640 });
  assert.deepEqual([reel.length, reel.width, reel.height], [500, 640, 360]);
  assert.equal(asked.length, 1, 'nothing is decoded until a frame is wanted');
  await reel.load(499);
  assert.equal(asked[1], 'http://h:8000/api/runs/R1/video_frame?path=02_jobs%2Fj%2Fbranches%2Fb1%20x.mp4&index=499&w=640');
  ctx.fetch = async () => ({ ok: false, status: 404 });
  assert.equal(await ctx.serverFrameReel({ url: 'http://h:8000/api/runs/R1/a.mp4', maxW: 640 }), null);
  assert.equal(await ctx.serverFrameReel({ url: 'blob:abc', maxW: 640 }), null);
});

// ---- playback by the browser's video player ----
function playbackPage() {
  const ctx = loadPage('playbackArtifacts', 'playbackFps', 'driveVideoPlayback', 'reconcileVideoPlayback', 'stopVideoPlayback', 'makeFrameReel', 'compareActiveArtifacts');
  const reel = (n) => ctx.makeFrameReel(n, 4, 4, async () => ({}));
  const lazy = (id, n = 40) => ({ id, lazyVideo: { outputFps: 10 }, videoUrl: `u/${id}`, videoFrames: reel(n) });
  const player = (art, over = {}) => ({ art, media: -1, video: { currentTime: 0, playbackRate: 1, ended: false, paused: false, pause() { this.paused = true; }, play() { this.paused = false; return Promise.resolve(); } }, ...over });
  const rendered = [];
  Object.assign(ctx, {
    renderCompareWipe: () => rendered.push(ctx.state.resFrameIdx),
    videoPlayback: { active: false, starting: false, arts: [], players: new Map(), failed: new WeakSet(), lastPaint: -1 },
    startVideoPlayback: () => {},
    state: { artifacts: [], compareLeftIdx: 0, compareRightIdx: 1, compareViewMode: 'wipe', resIsPlaying: true, resFrameIdx: 0, resSpeed: 1, processedFps: 15, fps: 15 },
  });
  return { ctx, lazy, player, rendered };
}

test('only lazily loaded Python videos with a reel qualify for the browser player', () => {
  const { ctx, lazy } = playbackPage();
  const a = lazy('a'), b = lazy('b');
  ctx.state.artifacts = [a, b];
  assert.equal(ctx.playbackArtifacts().length, 2);
  ctx.state.artifacts = [a, { id: 'worker', videoFrames: [{}, {}] }];  // a browser-engine result: plain frames
  assert.equal(ctx.playbackArtifacts(), null);
  ctx.state.artifacts = [a, { ...lazy('c'), videoFrames: null }];     // frames not set up yet
  assert.equal(ctx.playbackArtifacts(), null);
  ctx.videoPlayback.failed.add(b);
  ctx.state.artifacts = [a, b];
  assert.equal(ctx.playbackArtifacts(), null, 'a video the browser could not play stays on frame-by-frame');
});

test('the frame counter follows the presented frame, only repaints on a new one, and loops', () => {
  const { ctx, lazy, player, rendered } = playbackPage();
  const a = lazy('a'), b = lazy('b');
  const pa = player(a), pb = player(b);
  Object.assign(ctx.videoPlayback, { active: true, arts: [a, b], lastPaint: -1 });
  ctx.videoPlayback.players.set(a, pa); ctx.videoPlayback.players.set(b, pb);
  pa.media = 0.3; pa.video.currentTime = 0.3; pb.video.currentTime = 0.3;   // 10 fps: frame 3
  ctx.driveVideoPlayback();
  ctx.driveVideoPlayback();
  assert.deepEqual(rendered, [3], 'the same presented frame is not painted twice');
  pa.media = 0.31; ctx.driveVideoPlayback();
  assert.deepEqual(rendered, [3], 'still frame 3 (rounded)');
  pa.media = 1.0; pa.video.currentTime = 1.0; ctx.driveVideoPlayback();
  assert.equal(ctx.state.resFrameIdx, 10);
  pb.video.currentTime = 2.0; ctx.driveVideoPlayback();  // the follower drifted far
  assert.equal(pb.video.currentTime, 1.0, 'followers are pulled back to the master');
  pa.media = 3.95; ctx.driveVideoPlayback();             // past the last frame (40 at 10 fps): loop
  assert.equal(pa.video.currentTime, 0);
  assert.equal(pb.video.currentTime, 0);
});

test('pausing stops the players and repaints the exact numbered frame', () => {
  const { ctx, lazy, player, rendered } = playbackPage();
  const a = lazy('a');
  const pa = player(a);
  ctx.state.artifacts = [a, lazy('b')];
  Object.assign(ctx.videoPlayback, { active: true, arts: [a] });
  ctx.videoPlayback.players.set(a, pa);
  ctx.state.resIsPlaying = false;
  ctx.reconcileVideoPlayback();
  assert.equal(ctx.videoPlayback.active, false);
  assert.equal(pa.video.paused, true);
  assert.equal(rendered.length, 1);
});
