"""Persist P2f subprocess exit status without relying on interactive kernels."""
import argparse,json,subprocess,sys,time
from pathlib import Path

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('group',choices=('tests','bridge_finish','representation'));args=parser.parse_args()
    root=Path('output/p2f');root.mkdir(parents=True,exist_ok=True)
    command=[sys.executable,'-m','unittest','discover','-s','tests','-v'] if args.group=='tests' else [sys.executable,'tools/run_p2f.py','execute','--group',args.group]
    terminal=root/(args.group+'-exit.json')
    if terminal.exists():raise ValueError('Terminal record exists; no implicit reruns')
    with (root/(args.group+'.log')).open('wb') as stream:
        p=subprocess.Popen(command,stdout=stream,stderr=subprocess.STDOUT)
        (root/(args.group+'-process.json')).write_text(json.dumps({'pid':p.pid,'command':command,'unix':time.time()},indent=2),encoding='utf-8')
        code=p.wait()
    terminal.write_text(json.dumps({'exit_code':code,'command':command,'unix':time.time()},indent=2),encoding='utf-8')
    raise SystemExit(code)
