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

test('the whole page script parses, and the worker template string ends where it should', async () => {
  const fs = await import('node:fs');
  const vm = await import('node:vm');
  const h = fs.readFileSync(new URL('../../index.html', import.meta.url), 'utf8');
  const m = h.match(/<script>\n([\s\S]*)<\/script>/);
  assert.ok(m, 'page <script> not found');
  // A stray backtick (even inside a // comment) inside CV_WORKER_SOURCE ends the template early
  // and makes the whole page a syntax error.
  assert.doesNotThrow(() => new vm.Script(m[1], { filename: 'index.html' }));
  const marker = 'const CV_WORKER_SOURCE = `';
  const at = h.indexOf(marker);
  let i = at + marker.length;
  while (h[i] !== '`') { if (h[i] === '\\') i++; i++; }
  assert.match(h.slice(i, i + 4), /^`;\s/, 'the worker template must end with a backtick and semicolon');
});
