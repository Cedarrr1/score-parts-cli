"""Post-execution independent P2f completion audit; no registered script edits or API calls."""
from collections import Counter,defaultdict
from decimal import Decimal
import json,math,re,zipfile
from pathlib import Path
from score_parts.agent_tools import sha,write_json
from run_p2f import validate_registration
from cost_ledger import ledger


def read(path):return json.loads(Path(path).read_text(encoding='utf-8'))
def rows(path):return [json.loads(s) for s in Path(path).read_text(encoding='utf-8').splitlines()]

def monetary_trace(plan,receipt,events,prices):
    rates={k:Decimal(str(v)) for k,v in prices.items()};tokens=calls=0;cost=Decimal(0);pending=None;guards=Counter()
    for e in events:
        kind=e['event_type']
        if kind=='model_context':
            assert pending is None
            remaining=plan['limits']['tokens']-tokens
            assert e['input_estimate']+256<=remaining
            pending=min(1024,max(256,remaining-e['input_estimate']))
        elif kind=='model_usage':
            assert pending is not None
            i,o,h=[e[k] for k in ['tokens_in','tokens_out','cache_read']]
            assert all(type(x) is int and x>=0 for x in [i,o,h]) and h<=i and o<=pending
            calls+=1;tokens+=i+o
            cost+=(Decimal(i-h)*rates['input']+Decimal(h)*rates['cached']+Decimal(o)*rates['output'])/1000000
            if plan.get('budget_policy',{}).get('prices'):assert math.isclose(float(cost),e['cost_usd'],rel_tol=0,abs_tol=1e-12)
            pending=None
        elif kind in ['decision','tool_result','finish_rejected']:
            assert tokens<=plan['limits']['tokens']
            if kind=='decision':assert e['action']['tool'] not in ['load_skill','load_reference']
        elif kind=='budget_guard':
            guards[e['cause']]+=1
            if e['cause']=='next_request_estimate':assert e['input_estimate']+e['output_reserve']>plan['limits']['tokens']-tokens
    assert pending is None and tokens==receipt['usage']['tokens_in']+receipt['usage']['tokens_out']
    assert calls==receipt['controller_calls'] and tokens<=plan['limits']['tokens']
    if plan.get('budget_policy',{}).get('prices'):assert math.isclose(float(cost),receipt['cost_usd'],rel_tol=0,abs_tol=1e-12)
    return {'pass':True,'requests':calls,'measured_tokens':tokens,'standardized_fee_usd':float(cost),'guards':dict(guards)}


def finish_exposure(row,events):
    rejects=[(i,e) for i,e in enumerate(events) if e['event_type']=='finish_rejected']
    if not rejects:return None
    assert row['arm']=='validated-none' and 1<=len(rejects)<=2
    after=[e for e in events[rejects[0][0]+1:] if e['event_type']=='decision']
    return {'task_id':row['task_id'],'repeat':row['repeat'],'stratum':row['stratum'],'rejections':len(rejects),
            'success':row['success'],'modification_started':row['modification_started'],
            'actions_after_first_rejection':[e['action'] for e in after],
            'post_feedback_actual_patch':any(e['event_type']=='tool_result' and e['tool_name']=='apply_layout_patch' and e['tool_ok'] and not e['arguments'].get('dry_run') for e in events[rejects[0][0]+1:]),
            'stop_reason':row['stop_reason']}


def condition_summary(rr):
    output={}
    for arm in sorted({r['arm'] for r in rr}):
        output[arm]={}
        for st in ['all','feasible_repair','initially_satisfied','bounded_infeasible']:
            g=[r for r in rr if r['arm']==arm and(st=='all' or r['stratum']==st)]
            output[arm][st]={'runs':len(g),'successes':sum(r['success'] for r in g),'modification_started':sum(r['modification_started'] for r in g),'stops':dict(Counter(r['stop_reason'] for r in g)),
                'task_outcomes':{task:[r['success'] for r in sorted(g,key=lambda r:r['repeat']) if r['task_id']==task] for task in sorted({r['task_id'] for r in g})}}
    return output


def audit():
    evidence=Path('docs/p2f-evidence');inputs={};all_rows=[];fee_by_arm=defaultdict(float);traces=[];exposures=[];ledgers={};analyses={}
    for group,n in [('bridge_finish',108),('representation',72)]:
        root=Path('output/p2f')/group;regpath=root/'registration.json';reg=validate_registration(regpath)
        analysis=read(root/'analysis.json');analyses[group]=analysis
        assert analysis['matrix_cells']==n and analysis['all_engineering_audits_pass'] and len(analysis['initial_input_factor_checks'])==36
        assert read(Path('output/p2f')/(group+'-exit.json'))['exit_code']==0
        assert read(root/'terminal.json')['completed']==n and not read(root/'terminal.json')['errors']
        for p,h in analysis['input_hashes'].items():assert sha(p)==h;inputs[p]=h
        ledgerpath=evidence/(group+'-cost-ledger.json')
        ld=read(ledgerpath) if ledgerpath.exists() else ledger(root,ledgerpath,expected_cells=n,expected_requests=analysis['model_requests'])
        assert ld['cells']==n and ld['requests']==analysis['model_requests']
        for p,h in ld['input_hashes'].items():assert sha(p)==h;inputs[p]=h
        ledgers[group]={'path':str(ledgerpath),'sha256':sha(ledgerpath),'cells':n,'requests':ld['requests']}
        rr=rows(root/'results.jsonl');all_rows.extend(rr)
        for r in rr:
            f=Path(r['run_dir']);plan=read(f/'plan.json');receipt=read(f/'receipt.json');events=rows(f/'events.jsonl')
            assert not receipt['reviewed'] and not receipt['packaged']
            assert receipt['stop_reason']!='controller_error'
            budget=monetary_trace(plan,receipt,events,reg['spec']['prices']);fee_by_arm[r['arm']]+=budget['standardized_fee_usd']
            traces.append({'task_id':r['task_id'],'repeat':r['repeat'],'arm':r['arm'],**budget})
            exposure=finish_exposure(r,events)
            if exposure:exposures.append(exposure)
    assert len(all_rows)==180
    historical={}
    for name,arm,path in [('P2c','history_state-none','output/p2c/mechanism-development/results.jsonl'),('P2e','none-tokens','output/p2e/budget-development/results.jsonl')]:
        rr=[r for r in rows(path) if r['arm']==arm];assert len(rr)==36
        historical[name]={'source':path,'sha256':sha(path),'summary':condition_summary(rr),'interpretation':'Historical descriptive reference only. Not pooled with contemporary cells.'}
    unchanged={}
    for name in ['p2c','p2e']:
        p=Path(f'docs/{name}-evidence/mechanism-analysis.json');a=read(p)
        for file,h in a['input_hashes'].items():assert sha(file)==h
        unchanged[name]={'analysis_sha256':sha(p),'verified_input_files':len(a['input_hashes'])}
        manifest=read(f'docs/baselines/{name}-runtime.json');archive=Path(f'docs/baselines/{name}-runtime.zip')
        assert sha(archive)==manifest['archive_sha256']
        import hashlib
        with zipfile.ZipFile(archive) as z:
            for file,h in manifest['runtime']['files'].items():assert hashlib.sha256(z.read('score_parts/'+file.replace(chr(92),'/'))).hexdigest()==h
    manifest=read('docs/baselines/p2f-runtime.json')
    assert sha('docs/baselines/p2f-runtime.zip')==manifest['archive_sha256']
    assert manifest['runtime']==reg['runtime']['f']
    with zipfile.ZipFile('docs/baselines/p2f-runtime.zip') as z:
        for file,h in manifest['runtime']['files'].items():assert hashlib.sha256(z.read('score_parts/'+file.replace(chr(92),'/'))).hexdigest()==h
    calibration=read(evidence/'reservation-calibration.json')
    assert all(q['next_action'] is None and q['additional_request_count'] is None and q['counterfactual_success'] is None for q in calibration['frontiers'])
    for p,h in calibration['input_hashes'].items():assert sha(p)==h
    assert read(evidence/'tests.json')['tests']==104 and read(evidence/'tests.json')['exit_code']==0
    assert sha('output/p2f/tests.log')==read(evidence/'tests.json')['log_sha256']
    assert all(sha(p)==h for p,h in inputs.items())
    patterns=[re.compile(rb'sk-[A-Za-z0-9]{20,}'),re.compile(rb'Bearer\s+[A-Za-z0-9_-]{20,}',re.I)]
    scan=[]
    for folder in [Path('output/p2f'),evidence,Path('docs/p2f-specs')]:
        for p in folder.rglob('*'):
            if p.is_file() and p.suffix in ['.json','.jsonl','.log','.md']:
                raw=p.read_bytes();assert not any(regex.search(raw) for regex in patterns),str(p);scan.append(str(p))
    output={'classification':'Post-execution supplementary independent completion audit, no registered changes or new API calls',
        'complete':True,'date':'2026-11-25','cells':len(all_rows),'requests':sum(r['R'] for r in all_rows),
        'checks':{'registrations_and_frozen_inputs':True,'matrices_exact180':True,'independent_actual_input_and_artifact_audits':True,'decimal_usage_and_reservations':True,'source_and_delivery_flags':True,'archives_exact':True,'historical_inputs_unchanged':True,'no_counterfactual_continuations_invented':True,'tests104':True,'no_credentials_in_scanned_outputs':True},
        'historical_references':historical,'historical_hash_checks':unchanged,'new_condition_summary':condition_summary(all_rows),
        'paired_differences':{g:a['paired_differences'] for g,a in analyses.items()},'finish_exposures':exposures,
        'finish_effect_interpretation':{'feedback_exposed_runs':len(exposures),'benefit_identified':False if not exposures else None,'note':'No feedback exposure means no observed treatment mechanism; raw success differences cannot be credited to the guard.'},
        'ledgers':ledgers,'standardized_fee_usd_by_arm':dict(fee_by_arm),'actual_invoice_usd':None,
        'fee_note':'P2e frozen rates applied to all observed usage; c runtime did not meter money. These are standardized valuations, not invoice.',
        'monetary_traces':traces,'credential_scan_files':len(scan),'input_hashes':inputs,'script_sha256':sha(__file__)}
    write_json(evidence/'completion-audit.json',output)
    print(json.dumps({'cells':output['cells'],'requests':output['requests'],'complete':True,'standardized_fee_usd_by_arm':dict(fee_by_arm)},indent=2))
    return output

if __name__=='__main__':audit()
