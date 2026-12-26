import sys, cv2, numpy as np, json
from pathlib import Path
if len(sys.argv) < 3:
    print("Usage: s2r_score.py OUT_DIR GT_VIDEO", file=sys.stderr)
    sys.exit(2)
out, gtvid = Path(sys.argv[1]), sys.argv[2]
def frames(p, step=1, w=1280):
    cap = cv2.VideoCapture(p)
    if not cap.isOpened():
        raise RuntimeError(f"Cannot open video: {p}")
    fr = []; i = 0
    try:
        while True:
            ok, f = cap.read()
            if not ok: break
            if i % step == 0: fr.append(cv2.resize(f, (w, int(f.shape[0] * w / f.shape[1])), interpolation=cv2.INTER_AREA))
            i += 1
    finally:
        cap.release()
    return fr
gt = frames(gtvid)
orb = cv2.ORB_create(4000)
def kp(img):
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY); return orb.detectAndCompute(g, None)
bf = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=True)
def reg(src, dst):
    ks, ds = kp(src); kd, dd = kp(dst)
    if ds is None or dd is None: return None, 0
    m = bf.match(ds, dd)
    if len(m) < 12: return None, 0
    P = np.float32([ks[x.queryIdx].pt for x in m]); Q = np.float32([kd[x.trainIdx].pt for x in m])
    H, inl = cv2.findHomography(P, Q, cv2.RANSAC, 3.0)
    return H, int(inl.sum()) if inl is not None else 0
def zncc(a, b, mask):
    a = a[mask].astype(np.float64); b = b[mask].astype(np.float64)
    a -= a.mean(); b -= b.mean(); return float((a * b).sum() / np.sqrt((a * a).sum() * (b * b).sum() + 1e-9))
def psnr(a, b, mask):
    d = (a[mask].astype(np.float64) - b[mask].astype(np.float64)); mse = (d * d).mean(); return float(10 * np.log10(255**2 / max(mse, 1e-9)))
names = {'raw_reference': 'raw (one blended frame)', 'temporal_mean': 'B1 mean', 'temporal_median': 'B1 median', 'rpca_lowrank': 'B1 RPCA low-rank', 'dark_envelope_p10': 'B11 dark envelope p10', 'multiframe_sr_2x': 'B4 (2x)'}
pngs = {}
for p in out.rglob('*.png'):
    if p.parent.name == 'keyframes': continue
    if p.stem in names: pngs[p.stem] = p
if 'raw_reference' not in pngs:
    raise FileNotFoundError(f"raw_reference.png not found under {out}")
raw = cv2.imread(str(pngs['raw_reference']))
if raw is None:
    raise FileNotFoundError(pngs['raw_reference'])
best = (0, None, None)
for i in range(0, len(gt), 3):
    H, n = reg(raw, gt[i])
    if n > best[0]: best = (n, i, H)
if best[1] is None:
    raise RuntimeError("Could not register raw_reference to any GT frame")
print('GT frame matched to the raw baseline:', best[1], 'inliers', best[0])
gi = best[1]; gtf = gt[gi]
res = {}
for k, lab in names.items():
    if k not in pngs: continue
    img = cv2.imread(str(pngs[k]))
    if img is None: continue
    H, n = best[2], best[0]
    if img.shape[:2] != raw.shape[:2]:
        S = np.diag([raw.shape[1] / img.shape[1], raw.shape[0] / img.shape[0], 1.0]); H = H @ S
    if H is None: print(lab, 'could not register'); continue
    warped = cv2.warpPerspective(img, H, (gtf.shape[1], gtf.shape[0]))
    valid = cv2.warpPerspective(np.full(img.shape[:2], 255, np.uint8), H, (gtf.shape[1], gtf.shape[0])) > 0
    valid = cv2.erode(valid.astype(np.uint8), np.ones((25, 25), np.uint8)) > 0
    a = cv2.cvtColor(warped, cv2.COLOR_BGR2GRAY); b = cv2.cvtColor(gtf, cv2.COLOR_BGR2GRAY)
    res[lab] = dict(inliers=n, zncc=round(zncc(a, b, valid), 4), psnr_raw=round(psnr(a, b, valid), 2), mean_level_diff=round(float(a[valid].mean() - b[valid].mean()), 2), valid_frac=round(float(valid.mean()), 3))
for lab, v in res.items(): print(f'{lab:28s}', v)
with open(out.parent / (out.name + '_score.json'), 'w') as fh:
    json.dump(res, fh, indent=1)
