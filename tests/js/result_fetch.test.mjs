// A result that the server refuses is named in the log, never dropped silently.
import test from 'node:test';
import assert from 'node:assert/strict';
import { loadPage } from './harness.mjs';

test('a refused result video is logged with its HTTP status', async () => {
  const ctx = loadPage('buildPythonRunArtifacts');
  const logs = [];
  ctx.state = { apiToken: 't' };
  ctx.addLog = (m, level) => logs.push([level, m]);
  ctx.getApiHeaders = () => ({});
  ctx.fetchProtectedAssetBlobUrl = async (url) => ({ url, isObjectUrl: false });
  ctx.fetch = async () => ({ ok: false, status: 401 });
  ctx.assertSameSource = () => {};
  const out = [];
  const manifest = { artifacts: [{ id: 'b1_rpca', branch: 'B1_HOMOGRAPHY_RPCA', url: '/i.png', video_url: '/v.mp4' }] };
  await ctx.buildPythonRunArtifacts(manifest, { apiUrl: 'http://s', decodeLimit: 1, importAll: false, outputFps: 15, generation: 0 }, out);
  assert.equal(out.length, 1);
  assert.ok(logs.some(([level, m]) => level === 'WARN' && /b1_rpca/.test(m) && /401/.test(m)), JSON.stringify(logs));
});
