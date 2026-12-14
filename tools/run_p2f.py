"""P2f archived/current bridge and separately registered finish/representation probes.
Only standard-library imports at module scope: cell workers import the selected runtime first.
"""
import argparse
from concurrent.futures import ProcessPoolExecutor,as_completed
import hashlib
import json
import os
from pathlib import Path
import random
import subprocess
import sys
import time

SPECS=Path('docs/p2f-specs')


def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def read(path):return json.loads(Path(path).read_text(encoding='utf-8'))

def write(path,value):
    path=Path(path);tmp=path.with_suffix('.tmp');tmp.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8');tmp.replace(path)

def script_hashes():
    return {str(p):sha(p) for p in [Path('tools')/n for n in ('run_p2f.py','supervise_p2f.py','analyze_p2f.py','calibrate_p2f.py','audit_p2f.py','cost_ledger.py')]}

def validate_specs():
    frozen=read(SPECS/'freeze.json')
    assert {p.name for p in SPECS.iterdir() if p.is_file() and p.name!='freeze.json'}==set(frozen['files'])
    for name,digest in frozen['files'].items():
        if sha(SPECS/name)!=digest:raise ValueError('Frozen P2f specification changed')

def schedule(tasks,condition_list):
    rng=random.Random(20261125);ordered=sorted(tasks,key=lambda t:t['id']);rng.shuffle(ordered);cells=[]
    for repeat in range(3):
        for task in ordered:
            conditions=list(condition_list);rng.shuffle(conditions)
            for condition in conditions:cells.append({'task_id':task['id'],'repeat':repeat,'condition':condition})
    return cells

def register(group,output):
    validate_specs()
    from score_parts.dataset import runtime_identity,validate_dataset
    spec=read(SPECS/'experiment.json');tasks=[t for t in read(Path(spec['dataset'])/'tasks.json') if t['split']=='development']
    output=Path(output);output.mkdir(parents=True,exist_ok=False)
    runtime={'f':runtime_identity()}
    for tag,name in [('c','p2c'),('e','p2e')]:
        archive=read(Path(f'docs/baselines/{name}-runtime.json'))
        runtime[tag]=archive['runtime']
    archives={str(Path(f'docs/baselines/{name}-runtime.zip')):sha(Path(f'docs/baselines/{name}-runtime.zip')) for name in ['p2c','p2e']}
    reg={'spec':spec,'group':group,'schedule':schedule(tasks,spec['groups'][group]),'output':str(output.resolve()),
         'runtime':runtime,'archives':archives,'spec_freeze_sha256':sha(SPECS/'freeze.json'),
         'scripts':script_hashes(),'dataset':validate_dataset(spec['dataset'],check_runtime=False),'unix':time.time()}
    write(output/'registration.json',reg);return reg

def validate_registration(path):
    validate_specs();reg=read(path)
    from score_parts.dataset import runtime_identity,validate_dataset
    if reg['spec']!=read(SPECS/'experiment.json') or reg['spec_freeze_sha256']!=sha(SPECS/'freeze.json'):raise ValueError('Specification drift')
    if reg['scripts']!=script_hashes() or reg['runtime']['f']!=runtime_identity():raise ValueError('Registered code/runtime drift')
    for p,h in reg['archives'].items():
        if sha(Path(p))!=h:raise ValueError('Archived runtime changed')
    if validate_dataset(reg['spec']['dataset'],check_runtime=False)['freeze_sha256']!=reg['dataset']['freeze_sha256']:raise ValueError('Dataset drift')
    tasks=[t for t in read(Path(reg['spec']['dataset'])/'tasks.json') if t['split']=='development']
    if reg['schedule']!=schedule(tasks,reg['spec']['groups'][reg['group']]):raise ValueError('Schedule drift')
    return reg

def cell(path,index):
    reg=read(path);entry=reg['schedule'][index];condition=entry['condition'];tag=condition['runtime']
    package=Path('src').resolve() if tag=='f' else Path(f"tmp/p2f-p2{'c' if tag=='c' else 'e'}-runtime").resolve()
    sys.path.insert(0,str(package))
    from score_parts.agent import run
    from score_parts.model_adapter import APIController
    from score_parts.dataset import runtime_identity,validate_dataset
    from score_parts.benchmark import oracle
    from score_parts.diagnostics import STRATA,run_metrics
    identity=runtime_identity()
    if identity!=reg['runtime'][tag]:raise ValueError('Worker is not using the exact registered runtime')
    if not Path(sys.modules['score_parts'].__file__).resolve().is_relative_to(package):raise ValueError('Wrong Python import root')
    adapter=APIController()
    if adapter.configuration!=reg['spec']['model_configuration']:raise ValueError('Model configuration mismatch')
    task=next(t for t in read(Path(reg['spec']['dataset'])/'tasks.json') if t['id']==entry['task_id'])
    folder=Path(reg['output'])/'runs'/f"{task['id']}-{condition['id']}-{entry['repeat']}"
    kwargs={'controller':'agent','skill_mode':condition['skills'],'context_mode':'history_state',
            'adapter':adapter,'max_pages':task['max_pages'],'initial_layout':task['initial_layout'],
            'variant':'D2','token_budget':16000,'task_id':task['id'],'repeat':entry['repeat'],'load_policy':'strict',
            'projection_spec_sha256':sha(SPECS/'experiment.json')}
    if tag!='c':kwargs.update(tool_visibility='preloaded',budget_mode='tokens',prices=reg['spec']['prices'],
                              cost_limit_usd=.0048,raw_safety_tokens=64000)
    if tag=='f':kwargs.update(finish_policy=condition['finish_policy'],knowledge_placement=condition['knowledge_placement'])
    receipt=run(Path(reg['spec']['dataset'])/task['source'],task['part_id'],folder,**kwargs)
    events=[json.loads(x) for x in (folder/'events.jsonl').read_text(encoding='utf-8').splitlines()]
    metrics=run_metrics(events,max_pages=task['max_pages'])
    # The same independent covered-goal criterion is used for all generations; no label rewriting.
    passed=oracle(task,Path(reg['spec']['dataset']),receipt,folder)
    if task['expected']=='deliver':passed=bool(passed and receipt['geometric_pass'])
    result={'task_id':task['id'],'repeat':entry['repeat'],'arm':condition['id'],'family':task['family'],
            'difficulty':task['difficulty'],'stratum':STRATA[task['difficulty']],'success':passed,
            'stop_reason':receipt['stop_reason'],'hard_pass':receipt['hard_pass'],'geometric_pass':receipt['geometric_pass'],
            'usage':receipt['usage'],'wall_ms':receipt['wall_ms'],'runtime_tag':tag,
            'receipt_sha256':sha(folder/'receipt.json'),'events_sha256':sha(folder/'events.jsonl'),
            'registration_sha256':sha(path),'run_dir':str(folder),'finish_rejections':receipt.get('finish_rejections',0),**metrics}
    write(folder/'diagnostic-result.json',result)

def dispatch(path,index):
    reg=read(path);entry=reg['schedule'][index]
    log=Path(reg['output'])/'logs'/f"{index:03d}.log";log.parent.mkdir(exist_ok=True)
    with log.open('wb') as stream:
        result=subprocess.run([sys.executable,str(Path(__file__).resolve()),'cell','--registration',str(Path(path).resolve()),'--index',str(index)],stdout=stream,stderr=subprocess.STDOUT)
    if result.returncode:raise RuntimeError(f'Worker exited {result.returncode}, inspect {log}')
    folder=Path(reg['output'])/'runs'/f"{entry['task_id']}-{entry['condition']['id']}-{entry['repeat']}"
    return read(folder/'diagnostic-result.json')

def execute(path):
    reg=validate_registration(path)
    from score_parts.model_adapter import APIController
    if APIController().configuration!=reg['spec']['model_configuration']:raise ValueError('Model configuration mismatch')
    root=Path(reg['output'])
    with (root/'started.json').open('x',encoding='utf-8') as f:json.dump({'pid':os.getpid(),'registration_sha256':sha(path),'unix':time.time()},f)
    done=[];errors=[]
    with ProcessPoolExecutor(max_workers=4) as pool:
        futures={pool.submit(dispatch,path,i):i for i in range(len(reg['schedule']))}
        for future in as_completed(futures):
            index=futures[future]
            try:
                result=future.result();done.append(result)
                with (root/'results.jsonl').open('a',encoding='utf-8') as f:f.write(json.dumps(result,ensure_ascii=False)+'\n')
            except Exception as exc:errors.append({'index':index,'error':str(exc)})
            write(root/'progress.json',{'terminal':len(done)+len(errors),'completed':len(done),'total':len(reg['schedule']),'errors':errors,'updated_unix':time.time()})
            print(json.dumps({'terminal':len(done)+len(errors),'total':len(reg['schedule']),'index':index}),flush=True)
    write(root/'terminal.json',{'completed':len(done),'total':len(reg['schedule']),'errors':errors,'registration_sha256':sha(path),'unix':time.time()})
    if errors:raise RuntimeError('Errors retained; no automatic retries or reruns')
    from analyze_p2f import analyze
    analyze(path)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('stage',choices=('register','execute','cell'))
    parser.add_argument('--group',choices=('bridge_finish','representation'),default='bridge_finish')
    parser.add_argument('--output',type=Path);parser.add_argument('--registration',type=Path);parser.add_argument('--index',type=int)
    args=parser.parse_args()
    output=args.output or Path('output/p2f')/args.group
    if args.stage=='register':
        reg=register(args.group,output);print(json.dumps({'cells':len(reg['schedule']),'registration':str(output/'registration.json')}))
    elif args.stage=='cell':cell(args.registration,args.index)
    else:execute(args.registration or output/'registration.json')
