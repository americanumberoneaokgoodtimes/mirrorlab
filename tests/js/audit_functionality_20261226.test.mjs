import test from 'node:test';
import assert from 'node:assert/strict';
import { loadPage } from './harness.mjs';

class El {
  constructor(tag) {
    this.tag = tag;
    this.children = [];
    this.className = '';
    this.textContent = '';
    this.title = '';
    this.checked = false;
    this._classes = new Set();
    this.classList = {
      add: (...cs) => cs.forEach((c) => this._classes.add(c)),
      remove: (...cs) => cs.forEach((c) => this._classes.delete(c)),
      toggle: (c, on) => {
        if (on === undefined) on = !this._classes.has(c);
        if (on) this._classes.add(c);
        else this._classes.delete(c);
        return on;
      },
      contains: (c) => this._classes.has(c),
    };
  }
  append(...c) { this.children.push(...c); }
  replaceChildren(...c) { this.children = c; }
}

test('renderManifestSummary populates forensic summary cells and hides on null', () => {
  const ctx = loadPage('renderManifestSummary');
  const strip = new El('div');
  ctx.$ = (id) => (id === 'manifest-summary-strip' ? strip : null);
  ctx.document = { createElement: (t) => new El(t) };

  ctx.renderManifestSummary({
    mode: 'forensic',
    source_integrity: { status: 'verified' },
    case: { case_id: 'C-101', examiner: 'A. Smith' },
    artifacts: [{ id: 'b1_rpca' }, { id: 'b2_flow' }],
    warnings: ['w1'],
    branch_errors: [],
    branch_skips: [],
  });

  assert.equal(strip.classList.contains('hidden'), false);
  assert.equal(strip.children.length, 4);
  const text = strip.children.map((c) => c.children.map((x) => x.textContent).join(': ')).join(' | ');
  assert.match(text, /FORENSIC/);
  assert.match(text, /verified/);
  assert.match(text, /C-101 · A\. Smith/);
  assert.match(text, /2 artifacts · 0 err · 1 warn · 0 skip/);

  ctx.renderManifestSummary(null);
  assert.equal(strip.classList.contains('hidden'), true);
  assert.equal(strip.children.length, 0);
});

test('syncPreviewModeUi updates run button and dims B4/B5 in browser mode', () => {
  const ctx = loadPage('syncPreviewModeUi');
  const els = {
    'chk-preview': new El('input'),
    'btn-run-pipeline': new El('button'),
    'card-b4': new El('div'),
    'card-b5': new El('div'),
  };
  ctx.$ = (id) => els[id] || null;
  ctx.state = { engineMode: 'browser' };

  els['chk-preview'].checked = true;
  ctx.syncPreviewModeUi();
  assert.equal(els['btn-run-pipeline'].textContent, 'Run Preview (Non-Forensic)');
  assert.equal(els['card-b4'].classList.contains('opacity-50'), true);
  assert.equal(els['card-b5'].classList.contains('opacity-50'), true);

  els['chk-preview'].checked = false;
  ctx.syncPreviewModeUi();
  assert.equal(els['btn-run-pipeline'].textContent, 'Run Selected Branches');
  assert.equal(els['card-b4'].classList.contains('opacity-50'), false);
});

test('workspaceRows preserves mode, caseId, and examiner', () => {
  const ctx = loadPage('workspaceRows');
  const rows = ctx.workspaceRows({
    runs: [{ run_id: 'r1', source_file: 'a.mp4', size_mb: 2, has_manifest: true, mode: 'preview', case_id: 'C-9', examiner: 'Bob' }],
  });
  assert.equal(rows[0].mode, 'preview');
  assert.equal(rows[0].caseId, 'C-9');
  assert.equal(rows[0].examiner, 'Bob');
});
