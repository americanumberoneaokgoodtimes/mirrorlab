import sys, os, glob, tempfile, json, cv2, numpy as np
sys.path.insert(0,'/data/data/com.termux/files/home/git/mirrorlab')
os.chdir(tempfile.mkdtemp(dir='.'))
import MirrorLab as M
ROOT='/tmp/claude-100000/s/501004847466/scratchpad/sir2/pc/Postcard Dataset/Thick'
W=None
def load(p):
    im=cv2.imread(p); return im
    return cv2.resize(im,(W,int(im.shape[0]*s)),interpolation=cv2.INTER_AREA)
def indep_offset(img):
    """Independent of MirrorLab: the strongest off-centre peak of the image's own autocorrelation (windowed, mean removed)."""
    g=cv2.cvtColor(img,cv2.COLOR_BGR2GRAY).astype(np.float32); g-=g.mean()
    g*=np.outer(np.hanning(g.shape[0]),np.hanning(g.shape[1])).astype(np.float32)
    F=np.fft.rfft2(g); ac=np.fft.irfft2(F*np.conj(F),s=g.shape); ac=np.fft.fftshift(ac); ac/=ac.max()
    cy,cx=np.array(ac.shape)//2; yy,xx=np.mgrid[:ac.shape[0],:ac.shape[1]]
    r=np.hypot(yy-cy,xx-cx); m=(r>=6)&(r<=60); sub=np.where(m,ac,-1)
    iy,ix=np.unravel_index(np.argmax(sub),sub.shape); return int(ix-cx),int(iy-cy),float(sub[iy,ix])
rows=[]
for seq in sorted(os.listdir(ROOT)):
    for th in ('3','5','10'):
        d=f'{ROOT}/{seq}/{th}'
        if not os.path.isdir(d): continue
        try: f={k:glob.glob(f'{d}/*-{k}-*.png')[0] for k in ('m','g','r')}
        except IndexError: continue
        out={'seq':seq,'thick':int(th)}
        for k in ('m','g'):
            im=load(f[k]); det={}
            est=M.estimate_ghost([im,im,im],details=det)
            out[k]=('none:'+str(det.get('reason'))) if est is None else ('amb' if est['direction_ambiguous'] else f"({est['dx']},{est['dy']})")
            if est is not None and not est['direction_ambiguous']: out[k+'_dxy']=(est['dx'],est['dy'])
        out['r_indep']=indep_offset(load(f['r']))[:2]
        rows.append(out); print(out,flush=True)
json.dump(rows,open('ghost_sir2.json','w'))
