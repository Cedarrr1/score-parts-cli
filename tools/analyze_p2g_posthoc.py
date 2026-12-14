"""Post-hoc descriptive P2g analysis after registered rejection of tool_error.
No runtime changes, reruns, exclusions, or acceptance relaxation.
"""
from collections import Counter,defaultdict
import json,random
from pathlib import Path
from score_parts.agent_tools import sha,write_json
from score_parts.benchmark import oracle
from score_parts.diagnostics import run_metrics,stratified_summary
from audit_p2g_posthoc import audit_run,verifier_cache_info
from cost_ledger import ledger


def read(path):return json.loads(Path(path).read_text(encoding='utf-8'))

def validate_blocked_proposal(folder):
    folder=Path(folder)
    events=[json.loads(s) for s in (folder/'events.jsonl').read_text(encoding='utf-8').splitlines()]
    candidates={};failures=[]
    for e in events:
        if e['event_type']=='error':raise ValueError('Infrastructure/controller error cannot be relabeled')
        if e['event_type']!='tool_result':continue
        result=e['result']
        if not e['tool_ok']:
            args=e['arguments'];parent=candidates.get(args.get('candidate_id'))
            known_render=(e['tool_name']=='render_part' and parent is not None and parent['layout'] is not None and result['hint']=='Rendered candidate is immutable; use apply_layout_patch')
            known_extract=(e['tool_name']=='extract_part' and bool(candidates) and result['hint']=='Part already extracted; use existing candidate')
            if e['executor']!='model' or not (known_render or known_extract) or result['error_code']!='E_TOOL_INPUT' or result['artifacts']:
                raise ValueError('Unrecognized failed tool; not a certified already-completed bootstrap operation rejection')
            failures.append(e['turn'])
        for record in result.get('artifacts',[]):candidates[record['id']]=record
    if len(failures)!=1:raise ValueError('Missing or multiple blocked proposal failures')
    return {'classification':'Invalid model repetition of completed bootstrap operation, blocked without a new candidate','turn':failures[0],'retained_failure':True}

def bootstrap(rows,left,right):
    pairs=defaultdict(dict)
    for r in rows:
        if r['stratum']=='feasible_repair':pairs[(r['family'],r['task_id'],r['repeat'])][r['arm']]=int(r['success'])
    clusters=defaultdict(list)
    for (family,_,_),v in pairs.items():clusters[family].append(v[right]-v[left])
    rng=random.Random(20261125);families=sorted(clusters);samples=[]
    for _ in range(10000):
        values=[x for family in rng.choices(families,k=len(families)) for x in clusters[family]];samples.append(sum(values)/len(values))
    samples.sort();values=[x for v in clusters.values() for x in v]
    return {'left':left,'right':right,'metric':'artifact_success','delta':sum(values)/len(values),'ci95_exploratory':[samples[250],samples[9750]],'families':len(families),'pairs':len(values)}


def analyze(path):
    from run_p2g import validate
    reg=validate(path);root=Path(reg['output']);terminal=read(root/'terminal.json')
    if terminal['errors'] or terminal['completed']!=144:raise ValueError('Incomplete experiment')
    rows=[json.loads(s) for s in (root/'results.jsonl').read_text(encoding='utf-8').splitlines()]
    expected={(x['task_id'],x['condition']['id'],x['repeat']) for x in reg['schedule']};actual=[(r['task_id'],r['arm'],r['repeat']) for r in rows]
    if len(actual)!=144 or len(set(actual))!=144 or set(actual)!=expected:raise ValueError('Matrix coverage')
    tasks={t['id']:t for t in read(Path(reg['spec']['dataset'])/'tasks.json')}
    hashes={str(path):sha(path),str(root/'results.jsonl'):sha(root/'results.jsonl')};audits=[];histories={};controls={}
    for row in rows:
        folder=Path(row['run_dir'])
        if not folder.resolve().is_relative_to(root.resolve()):raise ValueError('Run outside experiment')
        audit=audit_run(folder);audits.append({'task_id':row['task_id'],'repeat':row['repeat'],'arm':row['arm'],**{k:v for k,v in audit.items() if k!='input_hashes'}});hashes.update(audit['input_hashes'])
        p=read(folder/'plan.json');r=read(folder/'receipt.json');task=tasks[row['task_id']]
        if row['receipt_sha256']!=sha(folder/'receipt.json') or row['registration_sha256']!=sha(path):raise ValueError('Result identity')
        if p['repair_strategy']!=row['arm'] or p['task_id']!=row['task_id'] or p['repeat']!=row['repeat'] or p['max_pages']!=task['max_pages'] or p['initial_layout']!=task['initial_layout'] or p['source_sha256']!=task['source_sha256']:raise ValueError('Task condition drift')
        if p['budget_policy']!={'mode':'tokens','prices':reg['spec']['prices'],'cost_limit_usd':None,'raw_safety_tokens':16000} or p['limits']!={'tokens':16000,'domain_calls':12,'modifications':3,'controller_steps':21}:raise ValueError('Budget drift')
        if p['projection_spec_sha256']!=sha('docs/p2g-specs/experiment.json'):raise ValueError('Projection spec drift')
        if r['controller_calls'] and p['model_configuration']!=reg['spec']['model_configuration']:raise ValueError('Actual model mismatch')
        if r['stop_reason'] in {'controller_error','verification_failed'}:raise ValueError('Execution error retained')
        if r['stop_reason']=='tool_error':
            validate_blocked_proposal(folder)

        for key in ['cost_usd','usage','wall_ms','stop_reason','repair_decisions','finish_rejections','geometric_pass','hard_pass','completion_actor']:
            if row[key]!=r[key]:raise ValueError('Result/receipt '+key)
        if row['signature']!=r['initial_signature']:raise ValueError('Result signature')
        events=[json.loads(s) for s in (folder/'events.jsonl').read_text(encoding='utf-8').splitlines()]
        for k,v in run_metrics(events,max_pages=task['max_pages']).items():
            if row[k]!=v:raise ValueError('Metric accounting '+k)
        passed=oracle(task,Path(reg['spec']['dataset']),r,folder)
        if task['expected']=='deliver':passed=bool(passed and r['geometric_pass'])
        if row['success']!=passed:raise ValueError('Independent artifact oracle')
        transcript=read(folder/'transcript.json')
        histories[(row['task_id'],row['repeat'],row['arm'])]=transcript[:4]
        if row['signature']=='satisfied' and (r['controller_calls'] or row['modification_started']):raise ValueError('Satisfied controls did work')
    # Compare bootstrap evidence exactly except real execution timestamps; timestamps remain in actual inputs and audits.
    checks=[]
    for task in reg['spec']['development_ids']:
        for repeat in range(3):
            entries=json.loads(json.dumps([histories[(task,repeat,s)] for s in reg['spec']['strategies']]))
            for h in entries:
                for item in h:
                    if 'observation' in item:item['observation'].get('provenance',{}).pop('time',None)
            if any(x!=entries[0] for x in entries):raise ValueError('Common bootstrap inputs differ')
            checks.append({'task_id':task,'repeat':repeat,'same_bootstrap_except_execution_timestamps':True})
    stats=stratified_summary(rows)
    for arm,groups in stats.items():
        for st,s in groups.items():
            rr=[r for r in rows if r['arm']==arm and(st=='all' or r['stratum']==st)];by_task=defaultdict(list)
            for r in rr:by_task[r['task_id']].append(r['success'])
            s.update(task_all_three_successes=sum(all(v) for v in by_task.values()),tasks=len(by_task),cost_usd=sum(r['cost_usd'] for r in rr),
                     cost_per_success_usd=sum(r['cost_usd'] for r in rr)/s['successes'] if s['successes'] else None,
                     stop_reasons=dict(Counter(r['stop_reason'] for r in rr)),wall_ms_total=sum(r['wall_ms'] for r in rr),runtime_completions=sum(r['completion_actor']=='runtime' for r in rr),
                     model_escalations=sum(r['stop_reason']=='escalated' for r in rr),model_requests=sum(r['R'] for r in rr))
    signatures={}
    for sig in sorted({r['signature'] for r in rows}):signatures[sig]=stratified_summary([r for r in rows if r['signature']==sig])
    comparisons=[bootstrap(rows,a,b) for a,b in [('rule_once_then_model','routed'),('rules','routed'),('model','routed'),('rules','rule_once_then_model'),('model','rule_once_then_model')]]
    nomination={}
    for arm in ['routed','rule_once_then_model']:
        s=stats[arm]['feasible_repair'];control=stats[arm]['initially_satisfied'];model=stats['model']['feasible_repair']
        nomination[arm]={'higher_success_than_both':s['successes']>max(stats[a]['feasible_repair']['successes'] for a in ['rules','model']),
                         'controls_all_pass_and_unmodified':control['successes']==control['runs'] and control['modification_started_runs']==0,
                         'cost_per_success_no_higher_than_model':s['cost_per_success_usd'] is not None and model['cost_per_success_usd'] is not None and s['cost_per_success_usd']<=model['cost_per_success_usd']}
        nomination[arm]['registered_engineering_gate_pass']=False
        nomination[arm]['eligible_for_new_holdout']=False
    ledgerpath=Path('docs/p2g-evidence/cost-ledger.json')
    ld=ledger(root,ledgerpath,expected_cells=144,expected_requests=sum(r['R'] for r in rows))
    hashes.update(ld['input_hashes'])
    if any(sha(p)!=h for p,h in hashes.items()):raise ValueError('Inputs changed during analysis')
    output={'classification':'Post-hoc descriptive supplement after preregistered tool_error rejection. All144 cells retained; no adoption or protocol relaxation',
            'matrix_cells':144,'model_requests':sum(r['R'] for r in rows),'all_engineering_audits_pass':False,'input_artifact_budget_audits_pass':True,'registered_acceptance_pass':False,'audits':audits,'bootstrap_checks':checks,
            'by_condition_stratum':stats,'by_initial_signature':signatures,'paired_success_differences':comparisons,'holdout_nomination':nomination,
            'policy_fee_usd':sum(r['cost_usd'] for r in rows),'actual_invoice_usd':None,'input_hashes':hashes,'registration_sha256':sha(path),
            'runtime':reg['runtime'],'scripts':reg['scripts'],'artifact_certificate_cache':verifier_cache_info(),'supplementary_scripts':{p:sha(p) for p in ['tools/analyze_p2g_posthoc.py','tools/audit_p2g_posthoc.py']},'cost_ledger_sha256':sha(ledgerpath),'rows':rows,'production_default_changed':False}
    write_json(root/'posthoc-analysis.json',output);write_json('docs/p2g-evidence/posthoc-analysis.json',output)
    print(json.dumps({'cells':144,'requests':output['model_requests'],'input_artifact_budget_audits_pass':True,'registered_acceptance_pass':False,'holdout_nomination':nomination},indent=2))
    return output

if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser();p.add_argument('registration',type=Path);analyze(p.parse_args().registration)
