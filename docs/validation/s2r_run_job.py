import sys, os, json, time, tempfile
from pathlib import Path
sys.path.insert(0,'/data/data/com.termux/files/home/git/mirrorlab'); sys.path.insert(0,'/data/data/com.termux/files/home/git/mirrorlab/tests')
os.chdir(tempfile.mkdtemp(dir='/tmp/claude-100000/s/501004847466/scratchpad/val'))
import MirrorLab as M
from fastapi.testclient import TestClient
runs=Path('runs'); runs.mkdir(exist_ok=True); M.RUNS_DIR=runs.resolve()
vid=Path(sys.argv[1])
with TestClient(M.app, base_url="http://127.0.0.1:8000") as c:
    r=c.post('/api/analyze',files={'file':(vid.name,vid.open('rb'),'application/octet-stream')}, data={})
    print(r.status_code); a=r.json()
    an=a['analysis']; print({k:an[k] for k in an if k in('roi_quad','width','height','frame_count','roi_confidence')}, list(a.keys())[:12])
    print(json.dumps({k:v for k,v in a.items() if k!='previews' and k!='analysis'},default=str)[:600])
    body={'run_id':a['run_id'],'roi_quad':an['roi_quad'],'branches':sys.argv[2].split(','),'params':{'analysis_res':'1280'}}
    r=c.post('/api/run',json=body); print(r.status_code,r.text[:200]); jid=r.json()['job_id']
    t0=time.time()
    while True:
        j=c.get(f'/api/jobs/{jid}').json()
        if j['status'] not in('queued','running'): break
        time.sleep(1)
    print(j['status'],j.get('error'),round(time.time()-t0),'s')
    m=j['manifest']
    for art in m['artifacts']: print(art.get('id'),art.get('path') or art.get('file'),art.get('width'),art.get('height'))
    print('WARNINGS:',m['warnings']); print([ (a['metrics'].get('alignment')) for a in m['artifacts'] if a['id']=='raw_baseline'])
    import shutil; shutil.copytree(runs/a['run_id'], sys.argv[3], dirs_exist_ok=True)
