"""Durable P2g test/experiment supervisor, no implicit retries."""
import argparse,json,subprocess,sys,time
from pathlib import Path
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('stage',choices=['tests','experiment']);a=p.parse_args();root=Path('output/p2g');root.mkdir(parents=True,exist_ok=True)
    cmd=[sys.executable,'-m','unittest','discover','-s','tests','-v'] if a.stage=='tests' else [sys.executable,'tools/run_p2g.py','execute']
    terminal=root/(a.stage+'-exit.json')
    if terminal.exists():raise ValueError('Terminal record exists')
    with (root/(a.stage+'.log')).open('wb') as f:
        child=subprocess.Popen(cmd,stdout=f,stderr=subprocess.STDOUT)
        (root/(a.stage+'-process.json')).write_text(json.dumps({'pid':child.pid,'unix':time.time(),'command':cmd}),encoding='utf-8');code=child.wait()
    terminal.write_text(json.dumps({'exit_code':code,'unix':time.time(),'command':cmd}),encoding='utf-8');raise SystemExit(code)
