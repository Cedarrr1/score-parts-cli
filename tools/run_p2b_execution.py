"""Run registered P2b execution phases after routing gates, with isolated process shards.
Credentials are inherited from the environment and never written into registration/logs.
"""
import argparse
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from score_parts.agent_tools import sha,write_json
from score_parts.dataset import validate_dataset


def launch(phase,workers=2):
    dataset=Path('benchmarks/p2-hard-v2'); root=Path('output/p2b')
    validated=validate_dataset(dataset)
    for policy in ('legacy','scope'):
        directory=root/f'routing-evaluation-{policy}'
        if not (directory/'summary.json').exists(): raise ValueError('Evaluation routing must finish first')
        rows=[json.loads(x) for x in (directory/'routing-results.jsonl').read_text(encoding='utf-8').splitlines()]
        if len(rows)!=96 or not all(r['usage'] is not None for r in rows):
            raise ValueError('Incomplete evaluation routing or usage unavailable')
    tasks=json.loads((dataset/'tasks.json').read_text(encoding='utf-8'))
    if phase=='smoke':
        groups=[['p2b-w01-overcompression','p2b-w03-page-target','p2b-w05-bounded']]
        arms=['agent-none','agent-progressive','agent-progressive-ack']; repeats=1
    else:
        if not (root/'execution-smoke/summary.json').exists(): raise ValueError('Long-score model smoke must finish first')
        smoke=[json.loads(x) for x in (root/'execution-smoke/results.jsonl').read_text(encoding='utf-8').splitlines()]
        if len(smoke)!=9 or any(r['stop_reason']=='controller_error' for r in smoke):
            raise ValueError('Smoke incomplete or provider/controller failures need review')
        families=sorted({t['family'] for t in tasks if t['split']=='evaluation'})
        groups=[[t['id'] for t in tasks if t['split']=='evaluation' and t['family'] in families[i::workers]] for i in range(workers)]
        arms=['workflow','rules','agent-none','agent-progressive','agent-progressive-ack']; repeats=3
    registration=root/f'execution-{phase}-registration.json'
    if registration.exists(): raise ValueError('Phase already registered; inspect existing process/results instead of restarting')
    jobs=[]
    for i,ids in enumerate(groups):
        output=root/('execution-smoke' if phase=='smoke' else f'execution-evaluation-shard{i+1}')
        command=[sys.executable,'-m','score_parts.benchmark','execute','--dataset',str(dataset),'--output',str(output),
                 '--split','development' if phase=='smoke' else 'evaluation','--description','D2','--repeats',str(repeats),'--arms',*arms]
        for task in ids: command.extend(['--task',task])
        jobs.append({'command':command,'output':str(output),'task_ids':ids})
    write_json(registration,{'freeze':validated['freeze_sha256'],'phase':phase,'workers':len(jobs),'jobs':jobs,
        'expected_runs':sum(len(j['task_ids']) for j in jobs)*len(arms)*repeats,
        'routing_hashes':{p:sha(root/f'routing-evaluation-{p}/summary.json') for p in ('legacy','scope')},
        'latency_note':'Concurrent work-family shards; wall times conditional on this host load. No independent agent delegation.'})
    def run_job(job):
        log=Path(job['output']+'.log')
        with log.open('x',encoding='utf-8') as stream:
            process=subprocess.Popen(job['command'],stdout=stream,stderr=subprocess.STDOUT,
                                     creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            write_json(Path(job['output']+'.process.json'),{'pid':process.pid,'command':job['command'],'output':job['output']})
            code=process.wait()
        write_json(Path(job['output']+'.exit.json'),{'pid':process.pid,'exit_code':code})
        if code: raise RuntimeError(f'Execution shard failed: {job["output"]}; inspect retained log')
        return job['output']
    with ThreadPoolExecutor(max_workers=workers) as executor:
        results=list(executor.map(run_job,jobs))
    write_json(root/f'execution-{phase}-complete.json',{'outputs':results,'registration_sha256':sha(registration)})
    print('completed',phase,results,flush=True)

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('phase',choices=['smoke','evaluation'])
    parser.add_argument('--workers',type=int,choices=[1,2],default=2)
    args=parser.parse_args(); launch(args.phase,args.workers)
