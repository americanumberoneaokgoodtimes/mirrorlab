// Runs the CV worker in plain global scope (not a node:vm context, where global lookups such as Math are 10-100x
// slower than in a browser) and hashes what it produces, so refactors of the worker can be checked byte for byte.
import crypto from 'node:crypto';
import { workerSourceText, loadPage } from '../harness.mjs';

const { makeOutputAssembler } = loadPage('makeMemoryOutputStore', 'makeOutputAssembler');  // the page's own functions

let loaded = false;
const posted = [];
let messageHook = null;
/** Called with every message the worker posts (progress, logs, done): tests use it to sample memory mid-run. */
export function setMessageHook(fn) { messageHook = fn; }

function ensureLoaded() {
  if (loaded) return;
  globalThis.self = { postMessage: (m) => { posted.push(m); if (messageHook) messageHook(m); } };
  globalThis.postMessage = globalThis.self.postMessage;
  // The hook evaluates inside the worker's own scope, so a test can swap one of its functions (the source is strict,
  // so its declarations are not properties of globalThis).
  (0, eval)(workerSourceText() + '\n;self.__eval = (code) => eval(code);');
  loaded = true;
}

/** Evaluate an expression inside the loaded worker's scope (for fault injection). */
export function workerEval(code) { ensureLoaded(); return globalThis.self.__eval(code); }

/** Deterministic textured scene with a bright block moving across it (RGBA frames). */
export function makeClip(n, W = 160, H = 96) {
  const out = [];
  for (let i = 0; i < n; i++) {
    const d = new Uint8ClampedArray(W * H * 4);
    for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) {
      const p = (y * W + x) * 4, b = 110 + 40 * Math.sin(x / 19) * Math.cos(y / 15) + ((x * 31 + y * 17) % 13);
      d[p] = b; d[p + 1] = b * 0.9; d[p + 2] = b * 0.8 + 20; d[p + 3] = 255;
      const bx = (i * 7) % (W - 30);
      if (x >= bx && x < bx + 30 && y > H * 0.45 && y < H * 0.62) d[p] = d[p + 1] = d[p + 2] = 250;
    }
    out.push(d);
  }
  return out;
}

/** The same scene with a faint copy of itself offset by (dx, dy): a double-image ghost B8 can find. */
export function makeGhostClip(n, W = 160, H = 96, dx = 6, dy = 3, strength = 0.35) {
  return makeClip(n, W, H).map((d) => {
    const out = new Uint8ClampedArray(d.length);
    for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) {
      const p = (y * W + x) * 4, q = (Math.max(0, y - dy) * W + Math.max(0, x - dx)) * 4;
      for (let c = 0; c < 3; c++) out[p + c] = d[p + c] * (1 - strength * 0.5) + d[q + c] * strength * 0.5 + ((x * 13 + y * 7 + c) % 5);
      out[p + 3] = 255;
    }
    return out;
  });
}

export const DEFAULT_PARAMS = {
  b1_frames: 0, frame_step: 1, sampling_mode: 'step', b1_lambda: 1.0, b1_clahe: 3.2, b4_sharp: 0.55, b3_gamma: 1.0,
  b5_strength: 0.5, gpu_mode: 'off', b7_mode: 'dstretch', b7_boost: 2.2, b9_sensitivity: 1.3,
};

/** Posts one job to the worker and resolves with its final 'done' message (or throws its error). */
export async function runWorkerPlain({ frames, width, height, branches, params = {}, extra = {}, assemble = true }) {
  ensureLoaded();
  posted.length = 0;
  const quad = [[0, 0], [width - 1, 0], [width - 1, height - 1], [0, height - 1]];
  await globalThis.self.onmessage({
    data: {
      frames: frames.map((f) => f.slice()), width, height, q: quad, rectW: width, rectH: height, refInsetMask: null,
      branches, rangeLabel: '[test]', cropOrigin: [0, 0], params: { ...DEFAULT_PARAMS, ...params }, ...extra,
    },
  });
  const err = posted.find((m) => m.type === 'error');
  if (err) throw new Error(err.error || err.message || 'worker error');
  const doneMsg = posted.find((m) => m.type === 'done');
  if (!doneMsg) throw new Error('worker posted no done message');
  // Reassemble a streamed result with the page's own assembler, exactly as runCvPipelineInWorker does.
  const asm = makeOutputAssembler();
  if (assemble) for (const m of posted) asm.accept(m);
  const done = assemble ? asm.finish(doneMsg) : doneMsg;
  return { done, posted: posted.slice(), streamed: Boolean(doneMsg.streamed) };
}

const bytesOf = (v) => {
  if (v instanceof ArrayBuffer) return Buffer.from(v);
  return Buffer.from(v.buffer, v.byteOffset, v.byteLength);
};
const sha = (parts) => { const h = crypto.createHash('sha256'); for (const p of parts) h.update(p); return h.digest('hex'); };

/** { outputId: { still, frames, count, metrics } } with SHA-256 over the raw bytes (metrics: over canonical JSON). */
export function hashOutputs(done) {
  const out = {};
  for (const o of done.outputs) {
    out[o.id] = {
      still: sha([bytesOf(o.still)]),
      frames: o.videoFrames ? sha(o.videoFrames.map(bytesOf)) : null,
      count: o.videoFrames ? o.videoFrames.length : 0,
      metrics: sha([Buffer.from(JSON.stringify(o.metrics || {}, (k, v) => (typeof v === 'number' ? Number(v.toPrecision(12)) : v)))]),
    };
  }
  return out;
}
