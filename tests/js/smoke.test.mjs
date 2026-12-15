import test from 'node:test';
import assert from 'node:assert/strict';
import { loadPage, loadWorker } from './harness.mjs';

test('the worker source evaluates and defines the lens glint detector', () => {
  assert.equal(typeof loadWorker().runLensGlintDetector, 'function');
});

test('page functions and consts can be cut out and run', () => {
  const page = loadPage('APP_VERSION', 'isQuadConvexAndValid', 'selectFrameIndices');
  assert.match(page.APP_VERSION, /-browser$/);
  assert.equal(typeof page.selectFrameIndices, 'function');
  assert.equal(page.isQuadConvexAndValid([[0, 0], [100, 0], [100, 100], [0, 100]]), true);
});

test('asking for a missing declaration is an error', () => {
  assert.throws(() => loadPage('noSuchFunction'), /no function or const named 'noSuchFunction'/);
});
