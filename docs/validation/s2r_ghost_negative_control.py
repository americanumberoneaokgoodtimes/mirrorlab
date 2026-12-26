import sys, os, tempfile, cv2
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import MirrorLab as M
S = os.environ.get('S2R_ROOT', '/tmp/s2r_data/S2R-Ref')
with tempfile.TemporaryDirectory() as td:
    os.chdir(td)
    for name in ['DSC_0006', 'DSC_0082', 'DSC_0087', 'DSC_0091', 'DSC_0098', 'DSC_0100']:
        for kind in ('blended', 'transmission_layer'):
            cap = cv2.VideoCapture(f'{S}/{kind}/{name}.mp4')
            if not cap.isOpened(): continue
            fr = []
            try:
                while True:
                    ok, f = cap.read()
                    if not ok: break
                    fr.append(cv2.resize(f, (960, 540), interpolation=cv2.INTER_AREA))
            finally:
                cap.release()
            if not fr: continue
            d = {}
            est = M.estimate_ghost(fr, details=d)
            print(name, kind, len(fr), '->', ('NONE reason=' + str(d.get('reason'))) if est is None else {k: est[k] for k in ('dx', 'dy', 'confidence', 'direction_ambiguous')})
