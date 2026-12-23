import sys, os, tempfile, cv2, numpy as np
sys.path.insert(0,'/data/data/com.termux/files/home/git/mirrorlab')
os.chdir(tempfile.mkdtemp(dir='.'))
import MirrorLab as M
for name in ['DSC_0006','DSC_0082','DSC_0087','DSC_0091','DSC_0098','DSC_0100']:
  for kind in ('blended','transmission_layer'):
    cap=cv2.VideoCapture(f'/tmp/claude-100000/s/501004847466/scratchpad/s2r_data/S2R-Ref/{kind}/{name}.mp4'); fr=[]
    while True:
        ok,f=cap.read()
        if not ok: break
        fr.append(cv2.resize(f,(960,540),interpolation=cv2.INTER_AREA))
    d={}
    est=M.estimate_ghost(fr,details=d)
    print(name,kind,len(fr),'->',('NONE reason='+str(d.get('reason'))) if est is None else {k:est[k] for k in('dx','dy','confidence','direction_ambiguous')})
