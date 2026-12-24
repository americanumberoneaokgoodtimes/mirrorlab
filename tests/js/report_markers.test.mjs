import test from 'node:test';
import assert from 'node:assert/strict';
import { loadPage } from './harness.mjs';

// T6.6: marker coordinates, the manifest sync rule and the report's content and escaping.
const P = loadPage('BROWSER_RECT_CAP', 'REPORT_SCHEMA', 'escapeHtml', 'applyH3', 'invertH3', 'annotationMapping', 'makeAnnotation', 'annotationPoint', 'buildForensicReportHtml', 'nativeToCompare', 'compareToNative', 'solveHomographyRectToQuad', 'computeRectifiedDimensions');

const QUAD = [[100, 50], [500, 80], [480, 380], [90, 340]];  // a skewed ROI in the decoded frame

test('rect <-> source mapping round-trips through the ROI homography', () => {
  const m = P.annotationMapping(QUAD, 440, 340);
  const corners = [[0, 0], [439, 0], [439, 339], [0, 339]];
  corners.forEach((c, i) => {
    const s = m.toSource(c[0], c[1]);
    assert.ok(Math.abs(s[0] - QUAD[i][0]) < 1e-6 && Math.abs(s[1] - QUAD[i][1]) < 1e-6, 'corner ' + i);
    const back = m.toRect(s[0], s[1]);
    assert.ok(Math.abs(back[0] - c[0]) < 1e-6 && Math.abs(back[1] - c[1]) < 1e-6);
  });
  assert.equal(P.annotationMapping(null, 440, 340), null);
  assert.equal(P.annotationMapping(QUAD, 1, 1), null);
});

const base = { id: 1, frame: 4, timeSec: 1.23456, sourceSha: 'abc', runId: 'r1', now: new Date('2026-01-02T03:04:05Z') };

test('a stage marker keeps the clicked source pixel and adds rectified coordinates inside the ROI', () => {
  const a = P.makeAnnotation({ ...base, target: 'stage', at: { x: 300, y: 200 }, quad: QUAD, quadBasis: 'roi quad on the stage' });
  assert.deepEqual(Array.from(a.source_xy), [300, 200]);
  assert.equal(a.clicked_space, 'decoded source frame');
  assert.equal(a.mapping_basis, 'roi quad on the stage');
  assert.equal(a.outside_roi, false);
  assert.equal(a.time_sec, 1.235);
  assert.equal(a.created_utc, '2026-01-02T03:04:05.000Z');
  const [rw, rh] = Array.from(P.computeRectifiedDimensions(QUAD));
  assert.ok(a.rectified_xy[0] > 0 && a.rectified_xy[0] < rw && a.rectified_xy[1] > 0 && a.rectified_xy[1] < rh);
  const out = P.makeAnnotation({ ...base, target: 'stage', at: { x: 10, y: 10 }, quad: QUAD, quadBasis: 'x' });
  assert.equal(out.outside_roi, true, 'outside the ROI is flagged, not hidden');
});

test('a comparator marker keeps the stream pixel and maps it to the source frame', () => {
  const m = P.annotationMapping(QUAD, 440, 340);
  const want = m.toSource(220, 170);
  const a = P.makeAnnotation({ ...base, target: 'compare', at: { x: 220, y: 170 }, artifact: 'b1_rpca', imageSize: { w: 440, h: 340 }, quad: QUAD, quadBasis: 'roi quad of the run' });
  assert.deepEqual(Array.from(a.rectified_xy), [220, 170]);
  assert.ok(Math.abs(a.source_xy[0] - want[0]) < 0.06 && Math.abs(a.source_xy[1] - want[1]) < 0.06);
  assert.equal(a.artifact_id, 'b1_rpca');
  assert.equal(a.clicked_space, 'rectified stream frame');
  // a 2x stream maps to the same source point
  const b = P.makeAnnotation({ ...base, target: 'compare', at: { x: 440, y: 340 }, artifact: 'b4_sr', imageSize: { w: 880, h: 680 }, quad: QUAD, quadBasis: 'q' });
  assert.ok(Math.abs(b.source_xy[0] - a.source_xy[0]) < 0.6 && Math.abs(b.source_xy[1] - a.source_xy[1]) < 0.6);
});

test('without a usable ROI a marker still records what was clicked and says nothing about the other space', () => {
  const a = P.makeAnnotation({ ...base, target: 'stage', at: { x: 5, y: 6 }, quad: null, quadBasis: null });
  assert.deepEqual(Array.from(a.source_xy), [5, 6]);
  assert.equal(a.rectified_xy, null);
  assert.equal(a.mapping_basis, null);
  const b = P.makeAnnotation({ ...base, target: 'compare', at: { x: 5, y: 6 }, artifact: 'x', imageSize: { w: 10, h: 10 }, quad: null });
  assert.deepEqual(Array.from(b.rectified_xy), [5, 6]);
  assert.equal(b.source_xy, null);
});

test('canvas <-> stream coordinates are inverses', () => {
  const [cx, cy] = P.nativeToCompare([100, 50], 200, 100, 400, 230, 30);
  const [nx, ny] = P.compareToNative({ width: 200, height: 120 }, 20, 400, 230, 30, cx, cy);
  assert.ok(Math.abs(nx - 100) < 1e-9 && Math.abs(ny - 50) < 1e-9);
});

function reportData(over = {}) {
  return {
    generatedUtc: '2026-01-02T03:04:05Z', version: '0.9.3', engine: 'browser',
    source: { file: 'clip<1>.avi', sha256: 'a'.repeat(64), fps: 15, fpsOrigin: 'container' },
    sourceIntegrity: 'not_rechecked', runId: 'browser_1', branches: ['B1_HOMOGRAPHY_RPCA', 'B9_LENS_GLINT'],
    roiQuad: QUAD, timeRange: '0 to 2 s, 30 frames',
    artifacts: [
      { id: 'b1_rpca', title: 'B1 · Low-rank', tier: 'FORENSIC', branch: 'B1', sha256: 'b'.repeat(64), metrics: { rank: 5, engine: 'browser', method: 'JS RPCA' }, imageDataUrl: 'data:image/png;base64,AAAA' },
      { id: 'b5', title: 'B5 <exploratory>', tier: 'EXPLORATORY', branch: 'B5', sha256: null, metrics: {}, imageDataUrl: 'javascript:alert(1)' },
    ],
    annotations: [{ id: 1, target: 'stage', frame_index: 3, time_sec: 1.2, rectified_xy: [214, 152], source_xy: [642, 418], outside_roi: false, mapping_basis: 'roi quad on the stage', note: '<img src=x onerror=alert(1)> lens?' }],
    exports: [{ file_name: 'v.webm', sha256: 'c'.repeat(64), note: 'lossy' }],
    engineNotes: ['B1 differs per engine'],
    ...over,
  };
}

test('the report has every section, the hashes, the marker and the disclosures', () => {
  const html = P.buildForensicReportHtml(reportData());
  for (const h of ['1. Source and run', '2. Findings recorded by the examiner', '3. Key panels', '4. Optical telemetry', '5. Chain of custody', '6. Methodology and limitations']) assert.ok(html.includes(h), h);
  assert.ok(html.includes('a'.repeat(64)) && html.includes('b'.repeat(64)) && html.includes('c'.repeat(64)));
  assert.ok(html.includes('214, 152') && html.includes('642, 418') && html.includes('frame 4 / 1.2 s'));
  assert.ok(html.includes('The original file is never modified'));
  assert.ok(html.includes('Absence of a detection is not proof of absence'));
  assert.ok(html.includes('B1 differs per engine'));
  assert.ok(html.includes('EXPLORATORY output present'), 'exploratory output carries a banner');
  assert.ok(html.includes('window.print()'));
  assert.ok(html.includes('JS RPCA'), 'method string is listed');
});

test('nothing from a file name, note or title can inject markup or script; only data:image URLs embed', () => {
  const html = P.buildForensicReportHtml(reportData());
  assert.ok(!html.includes('<img src=x'), 'note is escaped');
  assert.ok(html.includes('&lt;img src=x onerror=alert(1)&gt;'));
  assert.ok(html.includes('clip&lt;1&gt;.avi'));
  assert.ok(html.includes('B5 &lt;exploratory&gt;'));
  assert.ok(!html.includes('javascript:'), 'a non-image URL is never embedded');
  assert.ok(html.includes('src="data:image/png;base64,AAAA"'));
  assert.ok(html.includes('(image not embedded)'));
  assert.equal(P.escapeHtml(`a&b<c>"d'`), 'a&amp;b&lt;c&gt;&quot;d&#39;');
  assert.equal(P.escapeHtml(null), '');
});

test('a report without markers says so, and a run without exports lists none', () => {
  const html = P.buildForensicReportHtml(reportData({ annotations: [], exports: [] }));
  assert.ok(html.includes('No markers were placed.'));
  assert.ok(!html.includes('(export)'));
});

test('markers reach the browser manifest only for the current source, and never a Python run\'s sealed manifest', () => {
  const ctx = loadPage('annotationsForCurrentSource', 'syncAnnotationsToManifest');
  const preview = { textContent: '' };
  ctx.$ = () => preview;
  ctx.state = {
    engineMode: 'browser', uploadedSha: 'S1', manifest: { source_sha256: 'S1' },
    annotations: [{ id: 1, source_sha256: 'S1' }, { id: 2, source_sha256: 'OTHER' }],
  };
  ctx.syncAnnotationsToManifest();
  assert.deepEqual(JSON.parse(JSON.stringify(ctx.state.manifest.annotations)), [{ id: 1, source_sha256: 'S1' }]);
  assert.match(preview.textContent, /"annotations"/);
  ctx.state.engineMode = 'python';
  ctx.state.manifest = { source_sha256: 'S1' };
  ctx.syncAnnotationsToManifest();
  assert.equal(ctx.state.manifest.annotations, undefined, 'a sealed server manifest is not amended');
  ctx.state.engineMode = 'browser';
  ctx.state.manifest = { source_sha256: 'DIFFERENT' };
  ctx.syncAnnotationsToManifest();
  assert.equal(ctx.state.manifest.annotations, undefined, 'results of another source are not amended');
});
