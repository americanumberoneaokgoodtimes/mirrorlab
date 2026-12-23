import test from 'node:test';
import assert from 'node:assert/strict';
import { loadPage } from './harness.mjs';

test('the source file uses the source route and artifact paths are encoded per segment', () => {
  const { hvFileUrl } = loadPage('hvFileUrl');
  assert.equal(hvFileUrl('', 'r1', '00_source/a #1.mov'), '/api/runs/r1/source/a%20%231.mov');
  assert.equal(hvFileUrl('http://h', 'r1', '02_jobs/j/x y.png'), 'http://h/api/runs/r1/02_jobs/j/x%20y.png');
});

test('files are grouped source first, then jobs newest first, exports, records', () => {
  const { hvGroupFiles } = loadPage('HV_VIDEO_RE', 'HV_IMAGE_RE', 'HV_TEXT_RE', 'hvFileKind', 'hvGroupFiles');
  const f = (path, modified_utc) => ({ path, modified_utc });
  const groups = hvGroupFiles([
    f('manifest.json', '3'), f('02_jobs/old/a.mp4', '1'), f('02_jobs/new/a.png', '2'),
    f('01_exports/w.mp4', '4'), f('00_source/s.MOV', '0'),
  ]);
  assert.deepEqual(Array.from(groups, (g) => g.title), ['Source media', 'Job new', 'Job old', 'Exported clips', 'Run records']);
  assert.deepEqual(Array.from(groups, (g) => g.files[0].kind), ['video', 'image', 'video', 'video', 'text']);
  assert.equal(groups[1].files[0].name, 'a.png');
});

test('a frame time is shown only where the file supplies it', () => {
  const { hvFrameLabel } = loadPage('hvFrameLabel');
  const times = [0, 1, 1.25];
  assert.match(hvFrameLabel({ count: 3, fps: 4, timing_basis: 'pts', times }, 2), /1\.250 s \(file timestamps\)/);
  assert.match(hvFrameLabel({ count: 3, fps: 25, timing_basis: 'container_fps' }, 1), /0\.04 s \(constant 25\.00 fps\)/);
  for (const info of [{ count: 3, fps: 0, timing_basis: 'unknown' }, { count: 3, fps: 25 }]) {
    const label = hvFrameLabel(info, 1);
    assert.match(label, /time not recorded/);
    assert.doesNotMatch(label, / s[ (]/);
  }
});

test('the frame viewer states the decoded size and a token download over the limit asks first (audit R-06)', async () => {
  const fs = await import('node:fs');
  const page = fs.readFileSync(new URL('../../index.html', import.meta.url), 'utf8');
  assert.match(page, /shown at \$\{img\.naturalWidth\}×\$\{img\.naturalHeight\} of \$\{info\.width\}×\$\{info\.height\} px/);
  assert.match(page, /f\.size_bytes > HV_CONFIRM_BYTES && !window\.confirm/);
  assert.match(page, /video_frame\?\$\{q\}&index=\$\{n\}&w=\$\{frameW\}/);
});
