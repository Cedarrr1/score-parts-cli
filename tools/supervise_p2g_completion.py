"""Persist post-hoc-only audit process status; no model calls or runtime edits."""
import argparse,json,subprocess,sys,time
from pathlib import Path
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('stage',choices=['posthoc','completion']);a=p.parse_args();root=Path('output/p2g')
    cmd=[sys.executable,'tools/analyze_p2g_posthoc.py','output/p2g/development/registration.json'] if a.stage=='posthoc' else [sys.executable,'tools/audit_p2g_completion.py']
    terminal=root/(a.stage+'-exit.json')
    if terminal.exists():raise ValueError('Existing terminal record; no implicit replay')
    with (root/(a.stage+'.log')).open('wb') as f:
        child=subprocess.Popen(cmd,stdout=f,stderr=subprocess.STDOUT)
        (root/(a.stage+'-process.json')).write_text(json.dumps({'pid':child.pid,'unix':time.time(),'command':cmd}),encoding='utf-8');code=child.wait()
    terminal.write_text(json.dumps({'exit_code':code,'unix':time.time(),'command':cmd}),encoding='utf-8');raise SystemExit(code)
