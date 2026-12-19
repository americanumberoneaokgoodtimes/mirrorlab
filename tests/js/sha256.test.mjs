import test from 'node:test';
import assert from 'node:assert/strict';
import crypto from 'node:crypto';
import { loadPage } from './harness.mjs';

const page = (win) => {
  const ctx = loadPage('buildSha256Tables', 'SHA256_TABLES', 'SHA256_K', 'SHA256_H0', 'SHA256_HASH_IMPL', 'SHA256_OF_ABC', 'SUBTLE_MAX_BYTES', 'subtleSha256State',
    'subtleSha256Usable', 'createSha256Stream', 'computeSha256Hex', 'sha256WorkerSource', 'hashFileInWorker', 'computeSha256OfFileStreaming');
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

test('computeSha256Hex uses crypto.subtle once it has reproduced the digest of "abc"', async () => {
  let calls = 0;
  const subtle = { digest: async (_alg, data) => { calls++; return crypto.createHash('sha256').update(Buffer.from(data.buffer ?? data, data.byteOffset ?? 0, data.byteLength)).digest().buffer.slice(0); } };
  const ctx = page({ crypto: { subtle } });
  const b = bytesOf(5000);
  assert.equal(await ctx.computeSha256Hex(b), node(b));
  assert.equal(calls, 2, 'one self-test call and one real call');
  assert.equal(await ctx.computeSha256Hex(bytesOf(10)), node(bytesOf(10)));
  assert.equal(calls, 3, 'the self-test is not repeated');
});

test('a subtle that returns a wrong digest for "abc" is never used', async () => {
  let calls = 0;
  const ctx = page({ crypto: { subtle: { digest: async () => { calls++; return new Uint8Array(32).fill(7).buffer; } } } });
  const b = bytesOf(300);
  assert.equal(await ctx.computeSha256Hex(b), node(b));
  assert.equal(calls, 1);  // only the self-test
});

test('a subtle that throws falls back to the JS hash', async () => {
  const ctx = page({ crypto: { subtle: { digest: async () => { throw new Error('nope'); } } } });
  const b = bytesOf(77);
  assert.equal(await ctx.computeSha256Hex(b), node(b));
});

test('the hash worker source computes the same digest and reports progress', async () => {
  const ctx = page({});
  const b = bytesOf(9 * 1024 * 1024 + 5);
  const file = { size: b.length, slice: (a, e) => ({ arrayBuffer: async () => b.slice(a, e).buffer }) };
  const posted = [];
  const self = { postMessage: (m) => posted.push(m) };
  const run = new Function('self', ctx.sha256WorkerSource() + '\nreturn self;');
  const w = run(self);
  await w.onmessage({ data: { file } });
  const digest = posted.find((m) => m.digest);
  assert.equal(digest.digest, node(b));
  assert.ok(posted.filter((m) => m.progress != null).length >= 2);
  assert.equal(posted.at(-1).digest, node(b));
});

test('a failing worker falls back to hashing on this thread', async () => {
  const ctx = page({});
  ctx.Worker = class { constructor() { throw new Error('blocked'); } };
  ctx.Blob = class {};
  ctx.URL = { createObjectURL: () => 'blob:x', revokeObjectURL: () => {} };
  const b = bytesOf(70000);
  const file = { size: b.length, slice: (a, e) => ({ arrayBuffer: async () => b.slice(a, e).buffer }) };
  assert.equal(await ctx.computeSha256OfFileStreaming(file), node(b));
});
