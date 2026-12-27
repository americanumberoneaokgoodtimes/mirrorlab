import test from 'node:test';
import assert from 'node:assert/strict';
import { loadPage, loadWorker, workerSourceText } from './harness.mjs';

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

test('every script in the page parses, and the worker is read from the inert template', async () => {
  const fs = await import('node:fs');
  const vm = await import('node:vm');
  const h = fs.readFileSync(new URL('../../index.html', import.meta.url), 'utf8');
  const scripts = [...h.matchAll(/<script>([\s\S]*?)<\/script>/g)].map((m) => m[1]);
  assert.ok(scripts.length >= 2, 'worker and page scripts');
  for (const code of scripts) assert.doesNotThrow(() => new vm.Script(code, { filename: 'index.html' }));
  // The HTML parser stops the worker script at the first closing tag, so none may appear inside it.
  const worker = workerSourceText();
  assert.ok(!/<\/script|<!--/i.test(worker));
  assert.match(worker, /self\.onmessage/);
  assert.match(h, /const CV_WORKER_SOURCE = document\.getElementById\('cv-worker-template'\)\.content\.querySelector\('script'\)\.textContent;/);
});
