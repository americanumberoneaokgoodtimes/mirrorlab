import test from 'node:test';
import assert from 'node:assert/strict';
import { loadPage } from './harness.mjs';

const P = loadPage('PREVIEW_SKIPPED_BRANCHES', 'PREVIEW_NOTE', 'previewExportRefusal', 'MANIFEST_COMMON_KEYS');

test('preview skips the two most expensive browser branches only', () => {
  assert.deepEqual(Array.from(P.PREVIEW_SKIPPED_BRANCHES).sort(), ['B4_MULTIFRAME_SR', 'B5_WINDOWSEAT']);
  assert.match(P.PREVIEW_NOTE, /NON-FORENSIC PREVIEW/);
});

test('a preview result refuses evidence exports; a forensic one does not', () => {
  P.state = { manifest: { mode: 'preview' } };
  assert.match(P.previewExportRefusal(), /NON-FORENSIC preview/);
  P.state = { manifest: { mode: 'forensic' } };
  assert.equal(P.previewExportRefusal(), null);
  P.state = { manifest: null };
  assert.equal(P.previewExportRefusal(), null);
});

test('the manifest mode key is part of the schema both engines share', () => {
  assert.ok(Array.from(P.MANIFEST_COMMON_KEYS).includes('mode'));
});
