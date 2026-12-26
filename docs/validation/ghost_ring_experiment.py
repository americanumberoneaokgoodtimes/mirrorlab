import sys, os, glob, tempfile, cv2, numpy as np, math, collections
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import MirrorLab as M
R = os.environ.get('SIR2_ROOT', '/tmp/sir2/pc/Postcard Dataset/Thick')
S = os.environ.get('S2R_ROOT', '/tmp/s2r_data/S2R-Ref')
orig = M.ghost_ring_hi
def make(frac): return lambda cw: int(min(M.GHOST_OFFSET_MAX, max(M.GHOST_RING[1], math.floor(cw * frac + 0.5))))
with tempfile.TemporaryDirectory() as td:
    os.chdir(td)
    try:
        for label, frac in (('5% (now)', 0.05), ('9%', 0.09)):
            M.ghost_ring_hi = make(frac)
            out = collections.defaultdict(collections.Counter)
            for th in ('3', '5', '10'):
                for f in glob.glob(f'{R}/*/{th}/*-r-*.png'):
                    im = cv2.imread(f)
                    if im is None: continue
                    d = {}; e = M.estimate_ghost([im, im, im], details=d)
                    out['r' + th]['none:' + str(d.get('reason')) if e is None else ('amb' if e['direction_ambiguous'] else f"({abs(e['dx'])},{abs(e['dy'])})")] += 1
            for f in glob.glob(f'{R}/*/*/*-g-*.png'):
                im = cv2.imread(f)
                if im is None: continue
                d = {}; e = M.estimate_ghost([im, im, im], details=d)
                out['g']['none' if e is None else 'DETECT'] += 1
            for k in ('blended', 'transmission_layer'):
                for f in sorted(glob.glob(f'{S}/{k}/*.mp4')):
                    cap = cv2.VideoCapture(f)
                    if not cap.isOpened(): continue
                    fr = []
                    try:
                        while True:
                            ok, x = cap.read()
                            if not ok: break
                            fr.append(cv2.resize(x, (960, 540), interpolation=cv2.INTER_AREA))
                    finally:
                        cap.release()
                    if not fr: continue
                    d = {}; e = M.estimate_ghost(fr, details=d)
                    out['clips']['none' if e is None else ('AMB' if e['direction_ambiguous'] else 'DETECT')] += 1
            print('=== ring', label)
            for k, v in out.items(): print(' ', k, dict(v))
    finally:
        M.ghost_ring_hi = orig
