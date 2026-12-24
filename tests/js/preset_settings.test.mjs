import test from 'node:test';
import assert from 'node:assert/strict';
import { loadPage } from './harness.mjs';

// T5.7: decode width, B1 step and the branch preset persist; the API token never does.
function setup(stored = null) {
  const ctx = loadPage('STORAGE_KEY_SETTINGS', 'PRESET_CHECKBOX_IDS', 'collectPresetSettings', 'applyPresetSettings', 'saveUserSettings', 'restoreUserSettings', 'getApiUrl');
  const els = {};
  const el = (id, o = {}) => (els[id] = { value: '', checked: false, disabled: false, ...o });
  for (const id of ctx.PRESET_CHECKBOX_IDS) el(id);
  el('imp-max-width', { value: '560', options: ['560', '720', '960', '360', '0'].map((value) => ({ value })) });
  el('param-b1-step', { value: '1' }); el('param-frame-step', { value: '1' });
  el('chk-mask-outside'); el('chk-show-grid'); el('chk-adjust-fps'); el('param-sampling-mode', { value: 'step' });
  el('api-url-input', { value: 'http://127.0.0.1:8000' });
  el('case-id-input', { value: '' }); el('examiner-input', { value: '' });
  el('api-token-input', { value: 'SECRET-TOKEN' });
  ctx.$ = (id) => els[id];
  ctx.state = { apiUrl: 'http://127.0.0.1:8000', apiToken: 'SECRET-TOKEN' };
  const store = new Map(stored ? [[ctx.STORAGE_KEY_SETTINGS, stored]] : []);
  ctx.localStorage = { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, v) };
  ctx.updateSamplingSummaryUi = () => { ctx.summaryCalls = (ctx.summaryCalls || 0) + 1; };
  return { ctx, els, store };
}

test('save then restore round-trips decode width, B1 step and the branch preset', () => {
  const a = setup();
  a.els['imp-max-width'].value = '960'; a.els['param-b1-step'].value = '4';
  a.els['chk-b1'].checked = true; a.els['chk-b7'].checked = true; a.els['chk-compvid'].checked = true;
  a.ctx.saveUserSettings();
  const b = setup(a.store.get(a.ctx.STORAGE_KEY_SETTINGS));
  b.ctx.restoreUserSettings();
  assert.equal(b.els['imp-max-width'].value, '960');
  assert.equal(b.els['param-b1-step'].value, '4');
  assert.equal(b.els['param-frame-step'].value, '4');
  const on = Object.keys(b.els).filter((k) => k.startsWith('chk-b') && b.els[k].checked || k === 'chk-compvid' && b.els[k].checked);
  assert.deepEqual(on.sort(), ['chk-b1', 'chk-b7', 'chk-compvid']);
  assert.ok(b.ctx.summaryCalls >= 1);
});

test('the API token is never written to storage', () => {
  const { ctx, store } = setup();
  ctx.saveUserSettings();
  const raw = store.get(ctx.STORAGE_KEY_SETTINGS);
  assert.ok(raw && !/SECRET-TOKEN/.test(raw) && !/token/i.test(raw));
});

test('stale or hand-edited entries cannot put the form in an impossible state', () => {
  const bad = JSON.stringify({ preset: { decodeWidth: '99999', b1Step: '500', branches: { 'chk-b2': 'yes', 'chk-nope': true, 'chk-b3': true, 'chk-b5': true } } });
  const { ctx, els } = setup(bad);
  els['chk-b5'].disabled = true;
  ctx.restoreUserSettings();
  assert.equal(els['imp-max-width'].value, '560');
  assert.equal(els['param-b1-step'].value, '1');
  assert.equal(els['chk-b2'].checked, false);
  assert.equal(els['chk-b3'].checked, true);
  assert.equal(els['chk-b5'].checked, false, 'a disabled control is left alone');
});

test('settings saved before presets existed still load', () => {
  const { ctx, els } = setup(JSON.stringify({ apiUrl: 'http://h:1', maskOutside: true }));
  ctx.restoreUserSettings();
  assert.equal(els['chk-mask-outside'].checked, true);
  assert.equal(els['imp-max-width'].value, '560');
});
