import sys, os, json, time, tempfile, shutil
from pathlib import Path
if len(sys.argv) < 4:
    print("Usage: s2r_run_job.py VIDEO_PATH BRANCHES_CSV OUT_DIR", file=sys.stderr)
    sys.exit(2)
repo = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(repo)); sys.path.insert(0, str(repo / 'tests'))
import MirrorLab as M
from fastapi.testclient import TestClient
vid = Path(sys.argv[1])
with tempfile.TemporaryDirectory() as td:
    os.chdir(td)
    runs = Path('runs'); runs.mkdir(exist_ok=True); M.RUNS_DIR = runs.resolve()
    with TestClient(M.app, base_url="http://127.0.0.1:8000") as c:
        with vid.open('rb') as fh:
            r = c.post('/api/analyze', files={'file': (vid.name, fh, 'application/octet-stream')}, data={})
        if not r.ok:
            raise RuntimeError(f"/api/analyze failed ({r.status_code}): {r.text[:200]}")
        a = r.json()
        an = a['analysis']
        print({k: an[k] for k in an if k in ('roi_quad', 'width', 'height', 'frame_count', 'roi_confidence')}, list(a.keys())[:12])
        print(json.dumps({k: v for k, v in a.items() if k != 'previews' and k != 'analysis'}, default=str)[:600])
        body = {'run_id': a['run_id'], 'roi_quad': an['roi_quad'], 'branches': sys.argv[2].split(','), 'params': {'analysis_res': '1280'}}
        r = c.post('/api/run', json=body)
        if not r.ok:
            raise RuntimeError(f"/api/run failed ({r.status_code}): {r.text[:200]}")
        jid = r.json()['job_id']
        t0 = time.time()
        while True:
            j = c.get(f'/api/jobs/{jid}').json()
            if j['status'] not in ('queued', 'running'): break
            if time.time() - t0 > 1800:
                raise TimeoutError(f"Job {jid} timed out after 1800s")
            time.sleep(1)
        print(j['status'], j.get('error'), round(time.time() - t0), 's')
        m = j['manifest']
        for art in m['artifacts']: print(art.get('id'), art.get('path') or art.get('file'), art.get('width'), art.get('height'))
        print('WARNINGS:', m['warnings']); print([(a['metrics'].get('alignment')) for a in m['artifacts'] if a['id'] == 'raw_baseline'])
        shutil.copytree(runs / a['run_id'], sys.argv[3], dirs_exist_ok=True)
