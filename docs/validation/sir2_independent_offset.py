import os, glob, cv2, numpy as np, collections
ROOT = os.environ.get('SIR2_ROOT', '/tmp/sir2/pc/Postcard Dataset/Thick')
def off(img, rmin=8, rmax=45):
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY).astype(np.float32)
    g = cv2.Laplacian(cv2.GaussianBlur(g, (0, 0), 1.0), cv2.CV_32F)
    g *= np.outer(np.hanning(g.shape[0]), np.hanning(g.shape[1])).astype(np.float32)
    F = np.fft.rfft2(g); ac = np.fft.fftshift(np.fft.irfft2(F * np.conj(F), s=g.shape))
    ac /= (ac.max() or 1.0)
    cy, cx = np.array(ac.shape) // 2; yy, xx = np.mgrid[:ac.shape[0], :ac.shape[1]]; r = np.hypot(yy - cy, xx - cx)
    sub = np.where((r >= rmin) & (r <= rmax), ac, -9); iy, ix = np.unravel_index(np.argmax(sub), sub.shape)
    ring = ac[(r >= rmin) & (r <= rmax)]
    return (abs(ix - cx), abs(iy - cy)) if (ix - cx) > 0 or ((ix - cx) == 0 and iy - cy > 0) else (abs(ix - cx), -abs(iy - cy)), round(float(sub[iy, ix]), 3), round(float(np.median(ring)), 3)
res = collections.defaultdict(list)
for seq in sorted(os.listdir(ROOT)):
    for th in ('3', '5', '10'):
        fs = glob.glob(f'{ROOT}/{seq}/{th}/*-r-*.png')
        if not fs: continue
        im = cv2.imread(fs[0])
        if im is None: continue
        o, pk, med = off(im); res[th].append((seq, o, pk))
for th in ('3', '5', '10'):
    c = collections.Counter(o for _, o, pk in res[th] if pk > 0.08)
    print('thickness', th, 'mm: n', len(res[th]), 'confident (peak>0.08)', sum(c.values()), 'most common offsets', c.most_common(4), '| mean peak', round(np.mean([pk for *_, pk in res[th]]), 3) if res[th] else 0.0)
