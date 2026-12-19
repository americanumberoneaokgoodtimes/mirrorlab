import test from 'node:test';
import assert from 'node:assert/strict';
import { loadPage } from './harness.mjs';

// T5.2: remote assets are fetched (with the token) and saved from an object URL; local blob/data URLs click directly.
function setup(fetchImpl) {
  const ctx = loadPage('downloadUrlSafe');
  const clicks = [], revoked = [], logs = [], toasts = [];
  ctx.document = {
    createElement: () => { const a = { click() { clicks.push({ href: a.href, download: a.download }); }, remove() {} }; return a; },
    body: { appendChild() {} },
  };
  ctx.URL = { createObjectURL: () => 'blob:saved', revokeObjectURL: (u) => revoked.push(u) };
  ctx.getApiHeaders = () => ({ 'X-MirrorLab-Token': 'tok' });
  ctx.fetch = fetchImpl;
  ctx.addLog = (m, l) => logs.push([l, m]);
  ctx.showToast = (m, l) => toasts.push([l, m]);
  ctx.setTimeout = (f) => { f(); };
  return { ctx, clicks, revoked, logs, toasts };
}

test('a cross-origin backend URL is fetched with the token and saved from an object URL', async () => {
  const seen = [];
  const { ctx, clicks, revoked } = setup(async (url, opt) => { seen.push([url, opt.headers]); return { ok: true, blob: async () => ({}) }; });
  assert.equal(await ctx.downloadUrlSafe('http://127.0.0.1:8000/api/runs/r/a.png', 'a.png'), true);
  assert.deepEqual(seen, [['http://127.0.0.1:8000/api/runs/r/a.png', { 'X-MirrorLab-Token': 'tok' }]]);
  assert.deepEqual(clicks, [{ href: 'blob:saved', download: 'a.png' }]);
  assert.deepEqual(revoked, ['blob:saved']);
});

test('blob: and data: URLs are not fetched', async () => {
  const { ctx, clicks } = setup(async () => { throw new Error('must not fetch'); });
  await ctx.downloadUrlSafe('blob:abc', 'x.png');
  await ctx.downloadUrlSafe('data:image/png;base64,AA', 'y.png');
  assert.deepEqual(clicks.map((c) => c.href), ['blob:abc', 'data:image/png;base64,AA']);
});

test('an HTTP error or a blocked request is reported, not swallowed, and nothing is saved', async () => {
  for (const f of [async () => ({ ok: false, status: 401 }), async () => { throw new TypeError('Failed to fetch'); }]) {
    const { ctx, clicks, logs, toasts } = setup(f);
    assert.equal(await ctx.downloadUrlSafe('http://h/api/x.mp4', 'x.mp4'), false);
    assert.equal(clicks.length, 0);
    assert.equal(logs[0][0], 'ERROR');
    assert.equal(toasts[0][0], 'error');
  }
});
