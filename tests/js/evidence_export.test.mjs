// Browser evidence bundle (audit G-10) and the honest timing of fast exports (G-11).
import test from 'node:test';
import assert from 'node:assert/strict';
import crypto from 'node:crypto';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { execFileSync } from 'node:child_process';
import { loadPage } from './harness.mjs';

const sha = (b) => crypto.createHash('sha256').update(b).digest('hex');

function page() {
  const ctx = loadPage('buildStoredZip', 'buildBrowserEvidenceZip', 'exportTiming');
  Object.assign(ctx, {
    TextEncoder, DataView, Uint8Array,
    computeSha256Hex: async (b) => sha(new Uint8Array(b.buffer ?? b, b.byteOffset ?? 0, b.byteLength)),
    fetch: async (url) => ({ arrayBuffer: async () => Uint8Array.from(Buffer.from(url.slice(4))).buffer }),
  });
  return ctx;
}

const art = (id, body) => ({ id, dataUrl: `png:${body}` });
const manifest = { run_id: 'browser_1', artifacts: [{ id: 'a', sha256: sha('first') }, { id: 'b', sha256: sha('second') }] };

test('the bundle is a valid ZIP whose checksums verify', async () => {
  const ctx = page();
  const zip = await ctx.buildBrowserEvidenceZip(manifest, [art('a', 'first'), art('b', 'second')]);
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'mlzip-'));
  try {
    fs.writeFileSync(path.join(dir, 'b.zip'), zip);
    // Python's zipfile checks every CRC; then verify the listed hashes the way the README says to.
    execFileSync('python3', ['-I', '-c',
      'import sys,zipfile; z=zipfile.ZipFile(sys.argv[1]); assert z.testzip() is None; z.extractall(sys.argv[2])',
      path.join(dir, 'b.zip'), path.join(dir, 'out')]);
    const out = path.join(dir, 'out');
    execFileSync('sha256sum', ['-c', '--quiet', 'CHECKSUMS.sha256'], { cwd: out });
    execFileSync('sha256sum', ['-c', '--quiet', 'manifest.sha256'], { cwd: out });
    assert.equal(fs.readFileSync(path.join(out, 'artifacts/b.png'), 'utf8'), 'second');
    assert.deepEqual(JSON.parse(fs.readFileSync(path.join(out, 'manifest.json'))).run_id, 'browser_1');
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

test('a changed or missing artifact stops the export', async () => {
  const ctx = page();
  await assert.rejects(ctx.buildBrowserEvidenceZip(manifest, [art('a', 'first'), art('b', 'edited')]), /b does not match/);
  await assert.rejects(ctx.buildBrowserEvidenceZip(manifest, [art('a', 'first')]), /b is listed/);
});

test('exports above 30 fps say how much slower they play', () => {
  const { exportTiming } = page();
  assert.deepEqual({ ...exportTiming(60) }, { safeFps: 30, holdTicks: 1, slowFactor: 2 });
  assert.equal(exportTiming(240).slowFactor, 8);
  assert.deepEqual({ ...exportTiming(15) }, { safeFps: 15, holdTicks: 1, slowFactor: 1 });
  assert.deepEqual({ ...exportTiming(2.5) }, { safeFps: 5, holdTicks: 2, slowFactor: 1 });
});

test('a page served by a backend uses that address unless the user chose another', async () => {
  const run = async ({ origin, typed = 'http://127.0.0.1:8000', health = { version: '0.9.3' } }) => {
    const ctx = loadPage('adoptServingOrigin');
    const input = { value: typed };
    Object.assign(ctx, {
      location: { protocol: new URL(origin).protocol, origin }, state: { apiUrl: typed }, $: () => input,
      getApiUrl: () => input.value, getApiHeaders: () => ({}),
      fetch: async () => ({ ok: Boolean(health), json: async () => health }),
    });
    await ctx.adoptServingOrigin();
    return input.value;
  };
  assert.equal(await run({ origin: 'http://192.168.1.5:9000' }), 'http://192.168.1.5:9000');
  assert.equal(await run({ origin: 'http://127.0.0.1:5500', health: null }), 'http://127.0.0.1:8000');  // a static server
  assert.equal(await run({ origin: 'http://10.0.0.2:8000', typed: 'http://lab:8000' }), 'http://lab:8000');
});
