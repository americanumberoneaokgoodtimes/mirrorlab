import sys, os, glob, tempfile, cv2, numpy as np
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import MirrorLab as M
ROOT = os.environ.get('SIR2_ROOT', '/tmp/sir2/pc/Postcard Dataset/Thick')
def acpeak(img, dx, dy):
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY).astype(np.float32); g = cv2.Laplacian(cv2.GaussianBlur(g, (0, 0), 1.0), cv2.CV_32F)
    g *= np.outer(np.hanning(g.shape[0]), np.hanning(g.shape[1])).astype(np.float32)
    F = np.fft.rfft2(g); ac = np.fft.fftshift(np.fft.irfft2(F * np.conj(F), s=g.shape))
    ac /= (ac.max() or 1.0)
    cy, cx = np.array(ac.shape) // 2; return float(max(ac[cy + dy, cx + dx], ac[cy - dy, cx - dx]))
out = []
with tempfile.TemporaryDirectory() as td:
    os.chdir(td)
    for seq in sorted(os.listdir(ROOT)):
        d = f'{ROOT}/{seq}/3'; fs = glob.glob(f'{d}/*-r-*.png')
        if not fs: continue
        r = cv2.imread(fs[0])
        if r is None: continue
        before = acpeak(r, 14, 0)
        best = None
        for sgn in (1, -1):
            for a in (0.1, 0.2, 0.3, 0.4, 0.5):
                o = M._deconvolve_ghost_wiener(r, sgn * 14, 0, a); after = acpeak(o, 14, 0)
                if best is None or after < best[0]: best = (after, sgn, a)
        out.append((seq, round(before, 3), round(best[0], 3), best[1], best[2]))
        print(seq, 'ghost autocorr peak before', round(before, 3), 'after best deconv', round(best[0], 3), 'sign', best[1], 'alpha', best[2], flush=True)
if out:
    b = np.array([o[1] for o in out]); a = np.array([o[2] for o in out])
    print('mean before', b.mean().round(3), 'after', a.mean().round(3), 'reduced in', int((a < b).sum()), 'of', len(out))
