import sys, os, glob, tempfile, cv2, numpy as np, math
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import MirrorLab as M
R = os.environ.get('SIR2_ROOT', '/tmp/sir2/pc/Postcard Dataset/Thick')
def crop(im):
    h, w = im.shape[:2]; ch, cw = min(h, M.GHOST_MAX_H), min(w, M.GHOST_MAX_W); y0, x0 = (h - ch) // 2, (w - cw) // 2
    return M._ghost_luma(im)[y0:y0 + ch, x0:x0 + cw]
def ratio(pl, dx, dy, a):
    dec = M._ghost_wiener_plane(pl, dx, dy, a); s1, s2 = M._gradient_sparsity(dec, None); return s1 / max(math.sqrt(s2), 1e-12)
def analyse(im, dx, dy, alpha):
    pl = crop(im); s1, s2 = M._gradient_sparsity(pl, None); rin = s1 / max(math.sqrt(s2), 1e-12)
    true = min(ratio(pl, dx, dy, alpha), ratio(pl, -dx, -dy, alpha))
    ctrl = []
    for ang in (90, 45, 135):
        t = math.radians(ang); cx, cy = round(dx * math.cos(t) - dy * math.sin(t)), round(dx * math.sin(t) + dy * math.cos(t))
        ctrl.append(min(ratio(pl, cx, cy, alpha), ratio(pl, -cx, -cy, alpha)))
    return rin, true, min(ctrl)
rows = {'ghost r3': [], 'ghost r5': [], 'no-ghost g (best false peak)': []}
with tempfile.TemporaryDirectory() as td:
    os.chdir(td)
    for lab, pat, key in (('ghost r3', '3/*-r-*', 'ghost r3'), ('ghost r5', '5/*-r-*', 'ghost r5'), ('g', '*/*-g-*', 'no-ghost g (best false peak)')):
        for f in sorted(glob.glob(f'{R}/*/{pat}.png'))[:40]:
            im = cv2.imread(f)
            if im is None: continue
            d = {}; e = M.estimate_ghost([im, im, im], details=d)
            src = e if e is not None else d
            if 'dx' not in src: continue
            dx, dy = src['dx'], src['dy']
            if dx == 0 and dy == 0: continue
            rin, t, c = analyse(im, dx, dy, 0.3)
            rows[key].append(((rin - t) / rin * 100, (rin - c) / rin * 100))
for k, v in rows.items():
    if not v: print(k, 'no candidates'); continue
    a = np.array(v); print(f'{k:32s} n={len(a):2d}  gain at the candidate lag: mean {a[:,0].mean():+.2f}%   gain at control lags: mean {a[:,1].mean():+.2f}%   candidate beats control in {(a[:,0]>a[:,1]).sum()}/{len(a)}   gap mean {(a[:,0]-a[:,1]).mean():+.2f}%  min {(a[:,0]-a[:,1]).min():+.2f}%')
