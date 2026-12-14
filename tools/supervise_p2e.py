"""Persist terminal status independently of the interactive tool/kernel lifetime."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import time


def main():
    parser=argparse.ArgumentParser();parser.add_argument('stage',choices=('tests','experiment'));args=parser.parse_args()
    root=Path('output/p2e');root.mkdir(parents=True,exist_ok=True)
    if args.stage=='tests':
        command=[sys.executable,'-m','unittest','discover','-s','tests','-v']
    else:
        command=[sys.executable,'tools/run_p2e.py','execute','--workers','4']
    log=root/(args.stage+'.log');exit_path=root/(args.stage+'-exit.json')
    if exit_path.exists():raise ValueError('Terminal record already exists; do not overwrite prior run')
    with log.open('wb') as stream:
        process=subprocess.Popen(command,stdout=stream,stderr=subprocess.STDOUT)
        (root/(args.stage+'-process.json')).write_text(json.dumps({'pid':process.pid,'command':command,'started_unix':time.time()},indent=2),encoding='utf-8')
        code=process.wait()
    exit_path.write_text(json.dumps({'exit_code':code,'command':command,'finished_unix':time.time()},indent=2),encoding='utf-8')
    return code

if __name__=='__main__':raise SystemExit(main())
