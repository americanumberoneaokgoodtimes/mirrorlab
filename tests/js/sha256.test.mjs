import test from 'node:test';
import assert from 'node:assert/strict';
import crypto from 'node:crypto';
import { loadPage } from './harness.mjs';

const page = (win) => {
  const ctx = loadPage('SHA256_TABLES', 'SHA256_K', 'SHA256_H0', 'SHA256_HASH_IMPL', 'createSha256Stream', 'computeSha256Hex', 'computeSha256OfFileStreaming');
  ctx.window = win;
  return ctx;
};
const node = (b) => crypto.createHash('sha256').update(b).digest('hex');
const bytesOf = (n) => Uint8Array.from({ length: n }, (_, i) => (i * 31 + 7) & 255);

test('computeSha256Hex without crypto.subtle equals Node SHA-256', async () => {
  const ctx = page({});
  for (const n of [0, 55, 56, 63, 64, 65, 1000]) {
    const b = bytesOf(n);
    const got = await ctx.computeSha256Hex(b);
    assert.equal(got, node(b), `${n} bytes`);
    assert.match(got, /^[0-9a-f]{64}$/);
  }
  assert.equal(await ctx.computeSha256Hex(bytesOf(100).buffer), node(bytesOf(100)));
});

test('computeSha256Hex ignores a broken crypto.subtle', async () => {
  const ctx = page({ crypto: { subtle: { digest: async () => new ArrayBuffer(32) } } });
  const b = bytesOf(1000);
  assert.equal(await ctx.computeSha256Hex(b), node(b));
});

test('computeSha256OfFileStreaming without crypto.subtle equals Node SHA-256', async () => {
  const ctx = page({});
  const b = bytesOf(9 * 1024 * 1024 + 13);
  const file = { size: b.length, slice: (a, e) => ({ arrayBuffer: async () => b.slice(a, e).buffer }) };
  assert.equal(await ctx.computeSha256OfFileStreaming(file), node(b));
});
