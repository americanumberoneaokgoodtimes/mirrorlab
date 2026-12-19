// Loads pieces of index.html into a Node vm context so page code can be tested without a browser.
import fs from 'node:fs';
import vm from 'node:vm';

const html = () => fs.readFileSync(new URL('../../index.html', import.meta.url), 'utf8');

// [start, end) of the text between the backticks of the CV_WORKER_SOURCE template.
function workerSpan(h) {
  const marker = 'const CV_WORKER_SOURCE = `';
  const at = h.indexOf(marker);
  if (at < 0) throw new Error('CV_WORKER_SOURCE not found in index.html');
  let i = at + marker.length;
  while (h[i] !== '`') { if (h[i] === '\\') i++; i++; }
  return [at + marker.length, i];
}

const makeContext = (extra) => vm.createContext({
  console, performance, TextEncoder, TextDecoder, Blob, URL, setTimeout, clearTimeout, ...extra,
});

/** The worker's source text exactly as the browser builds the Blob (template literal evaluated). */
export function workerSourceText() {
  const h = html();
  const [a, b] = workerSpan(h);
  return vm.runInNewContext('`' + h.slice(a, b) + '`');
}

/** The browser CV engine: the worker's functions are properties of the returned context. */
export function loadWorker() {
  const h = html();
  const [a, b] = workerSpan(h);
  const src = vm.runInNewContext('`' + h.slice(a, b) + '`');
  const ctx = makeContext({ self: { postMessage() {} }, postMessage() {}, navigator: {} });
  vm.runInContext(src, ctx, { filename: 'cv-worker.js' });
  return ctx;
}

const parses = (code) => {
  try { new vm.Script(code); return true; } catch (e) {
    if (e.name === 'SyntaxError') return false;
    throw e;
  }
};

// Finds the declaration of `name` and returns { at, code }. The end is the first closing brace
// (function) or semicolon (const) at which the text parses, so braces inside strings, comments,
// template literals and regexes need no special handling.
function cutDeclaration(script, name) {
  const id = name.replace(/\$/g, '\\$');
  const re = new RegExp(
    `^([ \\t]*)(?:(?:async[ \\t]+)?function[ \\t*]+${id}[ \\t]*\\(|const[ \\t]+${id}[ \\t]*=)`, 'gm');
  const found = [...script.matchAll(re)];
  if (!found.length) throw new Error(`no function or const named '${name}' in the page script`);
  // Page-level declarations are the least indented; nested namesakes are ignored.
  const depth = Math.min(...found.map((m) => m[1].length));
  const top = found.filter((m) => m[1].length === depth);
  if (top.length > 1) throw new Error(`'${name}' is declared ${top.length} times in the page script`);
  const at = top[0].index;
  const endChar = top[0][0].trimStart().startsWith('const') ? ';' : '}';
  for (let end = script.indexOf(endChar, at); end >= 0; end = script.indexOf(endChar, end + 1)) {
    const code = script.slice(at, end + 1);
    if (parses(code)) return { at, code };
  }
  throw new Error(`could not find the end of '${name}'`);
}

/**
 * Evaluate the named page declarations (in page order) and expose each on the returned context.
 * Anything they use at call time (state, document, $) can be assigned to the context afterwards;
 * anything a const needs while being defined must be named too.
 */
export function loadPage(...names) {
  const h = html();
  const [a, b] = workerSpan(h);
  const start = h.indexOf("'use strict';", h.lastIndexOf('<script>', a));
  const end = h.indexOf('</script>', b);
  // The worker template is blanked so its functions cannot be mistaken for page functions.
  const script = h.slice(start, a) + h.slice(b, end);
  const cuts = names.map((name) => cutDeclaration(script, name)).sort((x, y) => x.at - y.at);
  const ctx = makeContext();
  const expose = names.map((n) => `globalThis[${JSON.stringify(n)}] = ${n};`);
  vm.runInContext(["'use strict';", ...cuts.map((c) => c.code), ...expose].join('\n'), ctx,
    { filename: 'page-declarations.js' });
  return ctx;
}
