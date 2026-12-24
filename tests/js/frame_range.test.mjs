// G-17 / plan task 15: the Frame Range import means frames of the SOURCE file; the resampling target must not change the seconds.
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { loadPage } from './harness.mjs';

test('frameRangeToSeconds uses the source rate only', () => {
  const { frameRangeToSeconds } = loadPage('frameRangeToSeconds');
  assert.deepEqual(Array.from(frameRangeToSeconds(31, 61, 30)), [1, 2], 'frames 31..61 of a 30 fps file are 1 s .. 2 s');
  assert.deepEqual(Array.from(frameRangeToSeconds(1, 1, 25)), [0, 0]);
  assert.deepEqual(Array.from(frameRangeToSeconds(5, 3, 10)), [0.4, 0.4], 'an end before the start collapses to the start');
});

test('the video import converts the range with the probed source rate, not the target rate', () => {
  const page = fs.readFileSync(new URL('../../index.html', import.meta.url), 'utf8');
  const i = page.indexOf("if (importOpts.scope === 'frame_range') {\n            //");
  assert.ok(i > 0, 'frame_range branch of the video import not found');
  const branch = page.slice(i, i + 500);
  assert.doesNotMatch(branch, /targetFps/, 'the target (resampling) rate must not convert source frame numbers');
  assert.match(branch, /frameRangeToSeconds\(importOpts\.startFrame, importOpts\.endFrame, probe\?\.detectedFps/);
});
