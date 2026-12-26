import sys, os, glob, tempfile, cv2, numpy as np, collections
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import MirrorLab as M
R = os.environ.get('SIR2_ROOT', '/tmp/sir2/pc/Postcard Dataset/Thick')
def shift(img, dx, dy):
    return cv2.warpAffine(img, np.float32([[1, 0, dx], [0, 1, dy]]), (img.shape[1], img.shape[0]), borderMode=cv2.BORDER_REFLECT)
def composite(g, r, n=12, k=0.55, step=(3, 1)):
    T = g.astype(np.float32) * 0.75
    return [np.clip(T + k * shift(r, step[0] * t, step[1] * t).astype(np.float32), 0, 255).astype(np.uint8) for t in range(n)]
def layer(frames, pct=10):
    st = np.stack(frames).astype(np.float32); env = np.percentile(st, pct, axis=0)
    return [np.clip(f.astype(np.float32) - env, 0, 255).astype(np.uint8) for f in frames]
def verdict(fr, truth=None):
    d = {}; e = M.estimate_ghost(fr, details=d)
    if e is None: return 'none:' + str(d.get('reason'))
    if e['direction_ambiguous']: return 'amb(%d,%d)' % (abs(e['dx']), abs(e['dy']))
    return 'det(%d,%d)' % (abs(e['dx']), abs(e['dy']))
out = collections.defaultdict(collections.Counter)
with tempfile.TemporaryDirectory() as td:
    os.chdir(td)
    for th, true in (('3', (14, 0)), ('5', (20, 5))):
        for rf in sorted(glob.glob(f'{R}/*/{th}/*-r-*.png'))[:12]:
            seq = Path(rf).parts[-3]; gfs = glob.glob(f'{R}/{seq}/{th}/*-g-*.png')
            if not gfs: continue
            r = cv2.imread(rf); g = cv2.imread(gfs[0])
            if r is None or g is None: continue
            fr = composite(g, r)
            for name, f in (('frames', fr), ('reflection layer', layer(fr))):
                v = verdict(f); ok = v.startswith(('det', 'amb')) and v.split('(')[1].rstrip(')') == f'{true[0]},{true[1]}'
                out[(th + 'mm ghost', name)]['correct offset' if ok else v.split('(')[0] if v.startswith(('det', 'amb')) else v] += 1
    gs = sorted(glob.glob(f'{R}/*/3/*-g-*.png'))
    for i in range(min(10, len(gs))):
        g = cv2.imread(gs[i]); rfree = cv2.imread(gs[(i + 5) % len(gs)])
        if g is None or rfree is None: continue
        fr = composite(g, rfree)
        for name, f in (('frames', fr), ('reflection layer', layer(fr))):
            v = verdict(f); out[('no ghost', name)]['DETECT ' + v if v.startswith(('det', 'amb')) else 'none'] += 1
for k, v in sorted(out.items()): print(k, dict(v))
