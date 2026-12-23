// The top banner collapses, says so to assistive tech, and remembers the choice.
import test from 'node:test';
import assert from 'node:assert/strict';
import { loadPage } from './harness.mjs';

function page(storage) {
  const classes = new Set();
  const attrs = {};
  const els = {
    'app-header': { classList: { toggle: (c, on) => (on ? classes.add(c) : classes.delete(c)) } },
    'btn-toggle-header': { textContent: '', title: '', setAttribute: (k, v) => { attrs[k] = v; } },
  };
  const ctx = loadPage('HEADER_COLLAPSED_KEY', 'setHeaderCollapsed');
  Object.assign(ctx, { $: (id) => els[id], localStorage: storage });
  return { ctx, els, classes, attrs };
}

test('collapsing and expanding updates the banner, the button and the saved choice', () => {
  const saved = new Map();
  const { ctx, els, classes, attrs } = page({ setItem: (k, v) => saved.set(k, v) });

  ctx.setHeaderCollapsed(true);
  assert.ok(classes.has('header-collapsed'));
  assert.equal(attrs['aria-expanded'], 'false');
  assert.equal(els['btn-toggle-header'].textContent, '▼');
  assert.equal(saved.get('mirrorlab_header_collapsed'), '1');

  ctx.setHeaderCollapsed(false);
  assert.ok(!classes.has('header-collapsed'));
  assert.equal(attrs['aria-expanded'], 'true');
  assert.equal(els['btn-toggle-header'].textContent, '▲');
  assert.equal(saved.get('mirrorlab_header_collapsed'), '0');
});

test('blocked storage does not stop the banner from collapsing', () => {
  const { ctx, classes } = page({ setItem: () => { throw new Error('blocked'); } });
  ctx.setHeaderCollapsed(true);
  assert.ok(classes.has('header-collapsed'));
});
