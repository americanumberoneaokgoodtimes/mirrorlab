import test from 'node:test';
import assert from 'node:assert/strict';
import { loadPage } from './harness.mjs';

class El {
  constructor() { this.children = []; this.checked = false; this.scrollTop = 0; this.scrollHeight = 1; }
  appendChild(c) { this.children.push(c); return c; }
  replaceChildren(...c) { this.children = c; }
}

function setup() {
  const ctx = loadPage('addLog', 'appendLogLine', 'renderLogViewer');
  const els = { 'log-viewer': new El(), 'chk-logs-warn-only': new El() };
  ctx.$ = (id) => els[id] ?? null;
  ctx.document = { createElement: () => new El(), createTextNode: (t) => new El(t) };
  ctx.state = { logs: [] };
  return { ctx, els };
}

test('addLog records the entry and writes one line to the log viewer', () => {
  const { ctx, els } = setup();
  ctx.addLog('hello');
  ctx.addLog('careful', 'WARN');
  assert.equal(ctx.state.logs.length, 2);
  assert.equal(els['log-viewer'].children.length, 2);
});

test('with warnings-only on, INFO is kept in state but not shown', () => {
  const { ctx, els } = setup();
  els['chk-logs-warn-only'].checked = true;
  ctx.addLog('hello');
  ctx.addLog('bad', 'ERROR');
  assert.equal(ctx.state.logs.length, 2);
  assert.equal(els['log-viewer'].children.length, 1);
});
