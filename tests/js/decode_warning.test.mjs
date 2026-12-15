import test from 'node:test';
import assert from 'node:assert/strict';
import { loadPage } from './harness.mjs';

function page() {
  const ctx = loadPage('renderDecodeWarning');
  const els = {};
  const el = () => {
    const e = { textContent: '', hidden: true };
    e.classList = { toggle(name, on) { if (name === 'hidden') e.hidden = !!on; } };
    return e;
  };
  ctx.$ = (id) => (els[id] ??= el());
  return { ctx, els };
}

test('banner shows the missing count and the backend warning when decode_complete is false', () => {
  const { ctx, els } = page();
  ctx.renderDecodeWarning({
    decode_complete: false, missing_count: 54, planned_count: 120,
    decode_warning: 'Decode incomplete: 54 of 120 planned frames were not decoded.',
  });
  assert.equal(els['decode-warning-banner'].hidden, false);
  assert.match(els['decode-warning-text'].textContent, /^54 of 120 planned frames missing\./);
  assert.match(els['decode-warning-text'].textContent, /Decode incomplete/);
});

test('banner stays hidden for a complete decode and clears on reset', () => {
  const { ctx, els } = page();
  ctx.renderDecodeWarning({ decode_complete: true, missing_count: 0, planned_count: 10 });
  assert.equal(els['decode-warning-banner'].hidden, true);
  ctx.renderDecodeWarning({ decode_complete: false, missing_count: 1, planned_count: 10, decode_warning: 'x' });
  assert.equal(els['decode-warning-banner'].hidden, false);
  ctx.renderDecodeWarning(null);
  assert.equal(els['decode-warning-banner'].hidden, true);
});

test('an older backend without the field does not raise a warning', () => {
  const { ctx, els } = page();
  ctx.renderDecodeWarning({ width: 1 });
  assert.equal(els['decode-warning-banner'].hidden, true);
});
