"""Hash-registered P2g four-strategy developmental experiment."""
import argparse,json,os,random,subprocess,sys,time
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor,as_completed
from score_parts.agent_tools import sha,write_json
from score_parts.dataset import runtime_identity,validate_dataset
from score_parts.repair import STRATEGIES,run_repair

ROOT=Path('output/p2g/development');SPECS=Path('docs/p2g-specs')
def read(p):return json.loads(Path(p).read_text(encoding='utf-8'))
def scripts():return {str(Path('tools')/n):sha(Path('tools')/n) for n in ['run_p2g.py','audit_p2g.py','analyze_p2g.py','supervise_p2g.py','diagnose_p2g.py','cost_ledger.py']}
def schedule(tasks):
    rng=random.Random(20261125);ordered=sorted(tasks,key=lambda t:t['id']);rng.shuffle(ordered);out=[]
    for repeat in range(3):
        for t in ordered:
            conditions=list(STRATEGIES);rng.shuffle(conditions)
            out.extend({'task_id':t['id'],'repeat':repeat,'condition':{'id':s}} for s in conditions)
    return out

def validate_specs():
    frozen=read(SPECS/'freeze.json')
    if {p.name for p in SPECS.iterdir() if p.is_file() and p.name!='freeze.json'}!=set(frozen['files']):raise ValueError('Specification file set drift')
    for file,h in frozen['files'].items():
        if sha(SPECS/file)!=h:raise ValueError('Specification drift')

def register():
    validate_specs();spec=read(SPECS/'experiment.json');validation=validate_dataset(spec['dataset'],check_runtime=False)
    tasks=[t for t in read(Path(spec['dataset'])/'tasks.json') if t['split']=='development']
    ROOT.mkdir(parents=True,exist_ok=False)
    reg={'spec':spec,'spec_freeze_sha256':sha(SPECS/'freeze.json'),'schedule':schedule(tasks),'runtime':runtime_identity(),'scripts':scripts(),
         'dataset':validation,'output':str(ROOT.resolve()),'unix':time.time(),'offline_signatures_sha256':sha('docs/p2g-evidence/offline-signatures.json'),
         'baseline_archive_sha256':sha('docs/baselines/p2f-runtime.zip')}
    write_json(ROOT/'registration.json',reg);print(json.dumps({'cells':len(reg['schedule']),'registration_sha256':sha(ROOT/'registration.json')}))

def validate(path):
    validate_specs();reg=read(path)
    if reg['runtime']!=runtime_identity() or reg['scripts']!=scripts() or reg['spec']!=read(SPECS/'experiment.json') or reg['spec_freeze_sha256']!=sha(SPECS/'freeze.json'):raise ValueError('Registered runtime/scripts/spec drift')
    if reg['dataset']['freeze_sha256']!=validate_dataset(reg['spec']['dataset'],check_runtime=False)['freeze_sha256']:raise ValueError('Data drift')
    tasks=[t for t in read(Path(reg['spec']['dataset'])/'tasks.json') if t['split']=='development']
    if reg['schedule']!=schedule(tasks) or reg['offline_signatures_sha256']!=sha('docs/p2g-evidence/offline-signatures.json') or reg['baseline_archive_sha256']!=sha('docs/baselines/p2f-runtime.zip'):raise ValueError('Schedule/baseline drift')
    return reg

def cell(path,index):
    reg=read(path)
    if runtime_identity()!=reg['runtime']:raise ValueError('Worker runtime mismatch')
    entry=reg['schedule'][index];task=next(t for t in read(Path(reg['spec']['dataset'])/'tasks.json') if t['id']==entry['task_id']);strategy=entry['condition']['id']
    folder=Path(reg['output'])/'runs'/f"{task['id']}-{strategy}-{entry['repeat']}"
    receipt=run_repair(Path(reg['spec']['dataset'])/task['source'],task['part_id'],folder,repair_strategy=strategy,max_pages=task['max_pages'],initial_layout=task['initial_layout'],
        prices=reg['spec']['prices'],token_budget=16000,task_id=task['id'],repeat=entry['repeat'],projection_spec_sha256=sha(SPECS/'experiment.json'))
    if receipt['controller_calls'] and read(folder/'plan.json')['model_configuration']!=reg['spec']['model_configuration']:raise ValueError('Actual model configuration mismatch')
    from score_parts.benchmark import oracle
    from score_parts.diagnostics import run_metrics,STRATA
    events=[json.loads(s) for s in (folder/'events.jsonl').read_text(encoding='utf-8').splitlines()]
    success=oracle(task,Path(reg['spec']['dataset']),receipt,folder)
    if task['expected']=='deliver':success=bool(success and receipt['geometric_pass'])
    result={'task_id':task['id'],'repeat':entry['repeat'],'arm':strategy,'family':task['family'],'difficulty':task['difficulty'],'stratum':STRATA[task['difficulty']],
            'success':success,'stop_reason':receipt['stop_reason'],'hard_pass':receipt['hard_pass'],'geometric_pass':receipt['geometric_pass'],
            'usage':receipt['usage'],'wall_ms':receipt['wall_ms'],'cost_usd':receipt['cost_usd'],'signature':receipt['initial_signature'],
            'completion_actor':receipt['completion_actor'],'repair_decisions':receipt['repair_decisions'],'finish_rejections':receipt['finish_rejections'],
            'receipt_sha256':sha(folder/'receipt.json'),'registration_sha256':sha(path),'run_dir':str(folder),**run_metrics(events,max_pages=task['max_pages'])}
    write_json(folder/'diagnostic-result.json',result)

def dispatch(path,index):
    reg=read(path);entry=reg['schedule'][index];log=Path(reg['output'])/'logs'/f'{index:03d}.log';log.parent.mkdir(exist_ok=True)
    with log.open('wb') as f:p=subprocess.run([sys.executable,str(Path(__file__).resolve()),'cell','--registration',str(Path(path).resolve()),'--index',str(index)],stdout=f,stderr=subprocess.STDOUT)
    if p.returncode:raise RuntimeError(f'Worker exit{p.returncode}: {log}')
    return read(Path(reg['output'])/'runs'/f"{entry['task_id']}-{entry['condition']['id']}-{entry['repeat']}"/'diagnostic-result.json')

def execute(path):
    reg=validate(path)
    from score_parts.model_adapter import APIController
    if APIController().configuration!=reg['spec']['model_configuration']:raise ValueError('Preflight model mismatch')
    root=Path(reg['output'])
    with (root/'started.json').open('x',encoding='utf-8') as f:json.dump({'pid':os.getpid(),'unix':time.time(),'registration_sha256':sha(path)},f)
    done=[];errors=[]
    with ProcessPoolExecutor(max_workers=4) as pool:
        jobs={pool.submit(dispatch,path,i):i for i in range(len(reg['schedule']))}
        for future in as_completed(jobs):
            index=jobs[future]
            try:
                result=future.result();done.append(result)
                with (root/'results.jsonl').open('a',encoding='utf-8') as f:f.write(json.dumps(result,ensure_ascii=False)+'\n')
            except Exception as exc:errors.append({'index':index,'error':str(exc)})
            write_json(root/'progress.json',{'completed':len(done),'terminal':len(done)+len(errors),'total':144,'errors':errors,'unix':time.time()})
            print(json.dumps({'terminal':len(done)+len(errors),'total':144,'index':index}),flush=True)
    write_json(root/'terminal.json',{'completed':len(done),'total':144,'errors':errors,'registration_sha256':sha(path)})
    if errors:raise RuntimeError('Failures retained; no automatic retries')
    from analyze_p2g import analyze
    analyze(path)

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('stage',choices=['register','execute','cell']);p.add_argument('--registration',type=Path,default=ROOT/'registration.json');p.add_argument('--index',type=int);a=p.parse_args()
    if a.stage=='register':register()
    elif a.stage=='execute':execute(a.registration)
    else:cell(a.registration,a.index)
