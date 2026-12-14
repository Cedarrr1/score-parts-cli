"""Audit and summarize P2f bridge/finish and knowledge-placement trials."""
from collections import defaultdict,Counter
import json,random
from pathlib import Path
from score_parts.agent_tools import sha,write_json
from score_parts.benchmark import oracle
from score_parts.verifier import verify_part
from score_parts.engine import inspect_score
from score_parts.diagnostics import stratified_summary,run_metrics
from audit_p2f import audit_model_inputs


def bootstrap(rows,left,right,metric):
    units=defaultdict(dict)
    for r in rows:
        if r['stratum']=='feasible_repair':units[(r['family'],r['task_id'],r['repeat'])][r['arm']]=float(r[metric])
    clusters=defaultdict(list)
    for (family,_,_),values in units.items():
        if left in values and right in values:clusters[family].append(values[right]-values[left])
    rng=random.Random(20261125);families=sorted(clusters);values=[x for v in clusters.values() for x in v];samples=[]
    for _ in range(10000):
        sample=[x for f in rng.choices(families,k=len(families)) for x in clusters[f]];samples.append(sum(sample)/len(sample))
    samples.sort()
    return {'left':left,'right':right,'metric':metric,'delta':sum(values)/len(values),'ci95_exploratory':[samples[250],samples[9750]],'families':len(families),'pairs':len(values)}


def analyze(registration):
    from run_p2f import validate_registration
    reg=validate_registration(registration);root=Path(reg['output'])
    terminal=json.loads((root/'terminal.json').read_text(encoding='utf-8'))
    if terminal['errors'] or terminal['completed']!=len(reg['schedule']):raise ValueError('Trial incomplete')
    rows=[json.loads(x) for x in (root/'results.jsonl').read_text(encoding='utf-8').splitlines()]
    expected={(x['task_id'],x['condition']['id'],x['repeat']) for x in reg['schedule']}
    actual=[(r['task_id'],r['arm'],r['repeat']) for r in rows]
    if len(set(actual))!=len(actual) or set(actual)!=expected:raise ValueError('Matrix incomplete/duplicate/extra')
    tasks={t['id']:t for t in json.loads((Path(reg['spec']['dataset'])/'tasks.json').read_text(encoding='utf-8'))}
    hashes={str(registration):sha(registration),str(root/'results.jsonl'):sha(root/'results.jsonl')};audits=[];initial={};cache={}
    for row in rows:
        f=Path(row['run_dir']);task=tasks[row['task_id']]
        if not f.resolve().is_relative_to(root.resolve()):raise ValueError('Run escapes experiment')
        values=[]
        for name in ('plan.json','receipt.json','events.jsonl','transcript.json'):
            p=f/name;hashes[str(p)]=sha(p);text=p.read_text(encoding='utf-8')
            values.append([json.loads(x) for x in text.splitlines()] if name.endswith('jsonl') else json.loads(text))
        plan,receipt,events,transcript=values
        condition=next(x['condition'] for x in reg['schedule'] if (x['task_id'],x['condition']['id'],x['repeat'])==(row['task_id'],row['arm'],row['repeat']))
        if plan['skills']!=condition['skills'] or plan['initial_layout']!=task['initial_layout'] or plan['max_pages']!=task['max_pages']:raise ValueError('Condition mismatch')
        if plan.get('finish_policy','legacy')!=condition['finish_policy'] or plan.get('knowledge_placement','duplicate')!=condition['knowledge_placement']:raise ValueError('Policy mismatch')
        if plan['limits']!={'tokens':16000,'domain_calls':12,'modifications':3,'controller_steps':21}:raise ValueError('Limits drift')
        if plan['model_configuration']!=reg['spec']['model_configuration'] or sha(f/'receipt.json')!=row['receipt_sha256'] or row['registration_sha256']!=sha(registration):raise ValueError('Receipt/config mismatch')
        source=Path(reg['spec']['dataset'])/task['source']
        if sha(source)!=task['source_sha256'] or receipt['reviewed'] or receipt['packaged']:raise ValueError('Source/delivery changed')
        if str(source) not in cache:cache[str(source)]=inspect_score(source)
        audit=audit_model_inputs(f,plan,receipt,events,transcript,cache[str(source)])
        for k,v in run_metrics(events,max_pages=task['max_pages']).items():
            if row[k]!=v:raise ValueError('Metric accounting differs: '+k)
        actual_pass=oracle(task,Path(reg['spec']['dataset']),receipt,f)
        if task['expected']=='deliver':actual_pass=bool(actual_pass and receipt['geometric_pass'])
        if actual_pass!=row['success']:raise ValueError('Artifact oracle mismatch')
        if receipt['selected_candidate']:
            report=verify_part(source,f/receipt['artifacts']['xml']['path'],task['part_id'],f/receipt['artifacts']['pdf']['path'],max_pages=task['max_pages'])
            if report!=receipt['verification']:raise ValueError('Fresh verifier differs')
        for e in events:
            if e['event_type']=='model_context':hashes[str(f/e['snapshot'])]=e['snapshot_sha256']
        initial[(row['task_id'],row['arm'],row['repeat'])]=json.loads((f/'model-inputs/001.json').read_text(encoding='utf-8'))
        audits.append({'task_id':row['task_id'],'arm':row['arm'],'repeat':row['repeat'],**audit})
    stats=stratified_summary(rows)
    for arm,g in stats.items():
        for st,s in g.items():
            rr=[r for r in rows if r['arm']==arm and(st=='all' or r['stratum']==st)]
            units=defaultdict(list)
            for r in rr:units[r['task_id']].append(r['success'])
            s['task_all_three_success_rate']=sum(all(v) for v in units.values())/len(units)
            s['usage_totals']={k:sum(r['usage'][k] or 0 for r in rr) for k in ('tokens_in','tokens_out','cache_read')}
            s['wall_ms_total']=sum(r['wall_ms'] for r in rr)
            s['finish_rejection_runs']=sum(r['finish_rejections']>0 for r in rr)
    pairs=[('p2c-none','p2e-none'),('p2e-none','validated-none')] if reg['group']=='bridge_finish' else [('duplicate-full','system-full')]
    paired=[bootstrap(rows,a,b,m) for a,b in pairs for m in ['success','modification_started']]
    checks=[]
    if reg['group']=='bridge_finish':
        for task in reg['spec']['development_ids']:
            for repeat in range(3):
                c=initial[(task,'p2c-none',repeat)];e=initial[(task,'p2e-none',repeat)];guard=initial[(task,'validated-none',repeat)]
                without_cost=json.loads(json.dumps(e));del without_cost['history'][-1]['state_card']['resources']['cost_budget']
                if c!=without_cost or e!=guard:raise ValueError('Initial bridge/finish inputs differ beyond registered factor')
                checks.append({'task_id':task,'repeat':repeat,'c_equals_e_without_cost_card':True,'e_equals_finish_before_feedback':True})
    else:
        for task in reg['spec']['development_ids']:
            for repeat in range(3):
                a=initial[(task,'duplicate-full',repeat)];b=initial[(task,'system-full',repeat)]
                restored=json.loads(json.dumps(b));source_card=a['history'][-1]['state_card'];target=restored['history'][-1]['state_card']
                for k in ('loaded_skills','loaded_references'):target[k]=source_card[k]
                if a!=restored:raise ValueError('Knowledge placement changed other initial information')
                checks.append({'task_id':task,'repeat':repeat,'only_loaded_maps_change':True})
    if not all(sha(Path(p))==h for p,h in hashes.items()):raise ValueError('Inputs changed during audit')
    output={'classification':'New exploratory developer trial; no historical success pooling or alias drift identification',
            'group':reg['group'],'registration_sha256':sha(registration),'matrix_cells':len(rows),'model_requests':sum(r['R'] for r in rows),
            'all_engineering_audits_pass':all(a['pass'] for a in audits),'audits':audits,'initial_input_factor_checks':checks,
            'by_condition_stratum':stats,'paired_differences':paired,'input_hashes':hashes,'scripts':reg['scripts'],
            'runtime':reg['runtime'],'rows':rows,'price_invoice_usd':None}
    write_json(root/'analysis.json',output);target=Path('docs/p2f-evidence');target.mkdir(exist_ok=True)
    write_json(target/(reg['group']+'-analysis.json'),output)
    print(json.dumps({'cells':len(rows),'requests':output['model_requests'],'audits_pass':output['all_engineering_audits_pass']}))
    return output


if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser();p.add_argument('registration',type=Path);analyze(p.parse_args().registration)
