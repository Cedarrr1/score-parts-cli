"""Analyze P2b artifacts without rewriting model runs or frozen fixtures."""
import argparse
import hashlib
import json
import random
from collections import defaultdict
from pathlib import Path
from score_parts.agent_tools import sha,write_json
from score_parts.benchmark import summarize,oracle
from score_parts.dataset import validate_dataset
from score_parts.verifier import verify_part

ROOT=Path('output/p2b')
DATASET=Path('benchmarks/p2-hard-v2')


def rows(path):
    return [json.loads(x) for x in Path(path).read_text(encoding='utf-8').splitlines() if x.strip()]


def require_matrix(observations, expected, keys):
    actual=[tuple(r[k] for k in keys) for r in observations]
    if len(set(actual)) != len(actual):
        raise ValueError('Duplicate matrix observation')
    missing=set(expected)-set(actual)
    extra=set(actual)-set(expected)
    if missing or extra:
        raise ValueError(f'Matrix coverage mismatch: missing={len(missing)} extra={len(extra)}')


def audit_run_contract(task, observation, plan, receipt, events, frozen, protocol, transcript):
    arm=observation['arm']
    controller='agent' if arm.startswith('agent') else arm
    mode='progressive' if arm.startswith('agent-progressive') else 'none'
    expected={
        'task_id':task['id'], 'repeat':observation['repeat'], 'controller':controller,
        'skills':mode, 'description_variant':'D2', 'source_sha256':task['source_sha256'],
        'part_id':task['part_id'], 'max_pages':task['max_pages'], 'initial_layout':task['initial_layout'],
        'load_policy':'idempotent' if arm=='agent-progressive-ack' else 'strict',
        'limits':frozen['runtime']['limits']}
    for key,value in expected.items():
        if plan.get(key)!=value:
            raise ValueError('Run contract mismatch: '+key)
    if controller=='agent' and plan.get('model_configuration')!=protocol['model_configuration']:
        raise ValueError('Run model configuration mismatch')
    if receipt['domain_calls']>plan['limits']['domain_calls'] or receipt['controller_calls']>plan['limits']['controller_steps']:
        raise ValueError('Call budget exceeded')
    domain=[e for e in events if e['event_type']=='tool_result']
    if len(domain)!=receipt['domain_calls']:
        raise ValueError('Tool event accounting mismatch')
    modifications=[e for e in domain if e['tool_name']=='apply_layout_patch' and e['tool_ok'] and not e['arguments'].get('dry_run')]
    if len(modifications)>plan['limits']['modifications']:
        raise ValueError('Modification budget exceeded')
    loaded=defaultdict(int); acknowledged=defaultdict(int)
    for e in events:
        if e['event_type'] in {'skill_loaded','reference_loaded'}:
            loaded[(e['event_type'],e['skill_name'])]+=1
        if e['event_type']=='load_acknowledged':
            acknowledged[(e['tool_name'],e['skill_name'])]+=1
    if any(count>1 for count in loaded.values()) or any(count>1 for count in acknowledged.values()):
        raise ValueError('Document loaded or acknowledged more than once')
    if acknowledged and plan['load_policy']!='idempotent':
        raise ValueError('Strict arm used acknowledgment')
    if sum(acknowledged.values())!=receipt.get('load_acknowledgments',0):
        raise ValueError('Acknowledgment accounting mismatch')
    if hashlib.sha256(transcript[0]['system'].encode()).hexdigest()!=plan['system_sha256']:
        raise ValueError('Run system prompt changed')
    measured=[e for e in events if e['event_type']=='model_usage']
    if receipt.get('usage_complete'):
        for key in ('tokens_in','tokens_out'):
            if sum(e[key] for e in measured)!=receipt['usage'][key]:
                raise ValueError('Token usage accounting mismatch')
    used=sum(e['tokens_in']+e['tokens_out'] for e in measured)
    if used>plan['limits']['tokens']:
        cumulative=0; exceeded_at=None
        for index,e in enumerate(events):
            if e['event_type']=='model_usage':
                cumulative+=e['tokens_in']+e['tokens_out']
                if cumulative>plan['limits']['tokens']:
                    exceeded_at=index; break
        if receipt['stop_reason']!='token_limit' or any(e['event_type']=='tool_result' for e in events[exceeded_at+1:]):
            raise ValueError('Mutation or continuation after token overrun')
    return {'contract_pass':True,'modifications':len(modifications),'usage_events':len(measured),
            'load_acknowledgments':sum(acknowledged.values()), 'usage_complete':receipt.get('usage_complete',False)}


def routing(split):
    fixtures={t['id']:t for t in json.loads((DATASET/'routing.json').read_text(encoding='utf-8'))}
    result={'policies':{},'sampling_note':'Eight distinct prompt texts per split. Work copies vary exposed index order; they are repeated observations, not independent intents.'}
    series={}
    for policy in ('legacy','scope'):
        group=rows(ROOT/f'routing-{split}-{policy}/routing-results.jsonl')
        expected=32*(1 if split=='development' else 3)
        if len(group)!=expected: raise ValueError('Routing phase incomplete')
        expected_keys={(t['id'],'D2','three',repeat) for t in fixtures.values() if t['split']==split
                       for repeat in range(1 if split=='development' else 3)}
        require_matrix(group,expected_keys,('task_id','variant','library','repeat'))
        if any(r.get('routing_policy') != policy for r in group):
            raise ValueError('Mixed routing policies in result file')
        units=defaultdict(list)
        for r in group: units[fixtures[r['task_id']]['prompt']].append(r)
        unsupported=[r for r in group if not r['required']]
        supported=[r for r in group if r['required']]
        result['policies'][policy]={'requests':len(group),'unique_prompts':len(units),
            'exact':sum(sum(r['exact'] for r in v)/len(v) for v in units.values())/len(units),
            'unsupported_exact':sum(r['exact'] for r in unsupported)/len(unsupported),
            'supported_exact':sum(r['exact'] for r in supported)/len(supported),
            'errors':sum(r['error'] is not None for r in group),
            'per_skill_summary':json.loads((ROOT/f'routing-{split}-{policy}/summary.json').read_text(encoding='utf-8'))}
        series[policy]={prompt:sum(r['exact'] for r in v)/len(v) for prompt,v in units.items()}
    clusters=defaultdict(list)
    fixture_by_prompt={t['prompt']:t for t in fixtures.values() if t['split']==split}
    for prompt in series['legacy']:
        clusters[fixture_by_prompt[prompt]['contrast_group']].append(series['scope'][prompt]-series['legacy'][prompt])
    values=[x for v in clusters.values() for x in v]
    rng=random.Random(20261124); samples=[]
    groups=list(clusters.values())
    for _ in range(10000):
        sample=[x for g in [rng.choice(groups) for _ in groups] for x in g]
        samples.append(sum(sample)/len(sample))
    samples.sort()
    result['paired_delta_scope_minus_legacy']={'delta':sum(values)/len(values),
        'contrast_clusters':len(groups),'ci95_exploratory':[samples[250],samples[9750]],
        'note':'Four contrast groups only; no claim of broad or unseen-intent generalization'}
    return result


def analyze(stage):
    result={'stage':stage,'analysis_script_sha256':sha(Path(__file__)),'dataset':validate_dataset(DATASET),
            'development_offline':json.loads((ROOT/'offline-development/summary.json').read_text(encoding='utf-8')),
            'routing_development':routing('development')}
    if stage in {'routing','complete'}: result['routing_evaluation']=routing('evaluation')
    if stage=='complete':
        audit_by_arm=defaultdict(list)
        fixtures={t['id']:t for t in json.loads((DATASET/'tasks.json').read_text(encoding='utf-8'))}
        registration=json.loads((ROOT/'execution-evaluation-registration.json').read_text(encoding='utf-8'))
        execution=[]; failures=[]; seen=set(); contracts=[]; fresh_checks=[]
        frozen=json.loads((DATASET/'freeze.json').read_text(encoding='utf-8'))
        protocol=json.loads((DATASET/'protocol.json').read_text(encoding='utf-8'))
        for job in registration['jobs']:
            folder=Path(job['output'])
            if not (folder/'summary.json').exists(): raise ValueError('Execution shard incomplete')
            for r in rows(folder/'results.jsonl'):
                key=(r['task_id'],r['arm'],r['repeat'])
                if key in seen: raise ValueError('Duplicate execution observation')
                seen.add(key)
                run_dir=folder/f"{r['task_id']}-{r['arm']}-{r['repeat']}"
                receipt=json.loads((run_dir/'receipt.json').read_text(encoding='utf-8'))
                plan=json.loads((run_dir/'plan.json').read_text(encoding='utf-8'))
                events=rows(run_dir/'events.jsonl')
                transcript=json.loads((run_dir/'transcript.json').read_text(encoding='utf-8'))
                contract=audit_run_contract(fixtures[r['task_id']],r,plan,receipt,events,frozen,protocol,transcript)
                contracts.append(contract)
                audit_by_arm[r['arm']].append({'receipt':receipt,'contract':contract,
                    'skill_loads':sum(e['event_type'] in {'skill_loaded','reference_loaded'} for e in events),
                    'first_domain_after_decisions':next((sum(e['event_type']=='decision' for e in events[:i]) for i,e in enumerate(events) if e['event_type']=='tool_result'),None)})
                if receipt.get('selected_candidate') and receipt.get('artifacts'):
                    task=fixtures[r['task_id']]
                    fresh=verify_part(DATASET/task['source'], run_dir/receipt['artifacts']['xml']['path'],
                                      task['part_id'], run_dir/receipt['artifacts']['pdf']['path'],max_pages=task['max_pages'])
                    old=receipt['verification']
                    if fresh['hard_pass']!=old['hard_pass'] or fresh['metrics'].get('pages')!=old['metrics'].get('pages') or sorted(f['code'] for f in fresh['findings'])!=sorted(f['code'] for f in old['findings']):
                        raise ValueError('Fresh covered-check verification changed')
                    fresh_checks.append({'task_id':r['task_id'],'arm':r['arm'],'repeat':r['repeat'],
                                         'hard_pass':fresh['hard_pass'],'pages':fresh['metrics'].get('pages')})
                if oracle(fixtures[r['task_id']],DATASET,receipt,run_dir)!=r['success']:
                    raise ValueError('Artifact verification differs from original result')
                execution.append(r)
                if not r['success']:
                    reason=r['stop_reason']
                    category=('unsatisfied_finish' if reason=='finished' else
                              'budget_without_target' if r.get('termination_kind')=='budget_stop' else
                              'protected_repeat' if reason=='repeated_action' else
                              'protected_no_progress' if reason=='no_progress' else
                              'unsupported_or_early_escalation' if reason=='escalated' else reason)
                    failures.append({'task_id':r['task_id'],'arm':r['arm'],'repeat':r['repeat'],
                        'difficulty':r['difficulty'],'category':category,'stop_reason':reason,
                        'hard_pass':r['hard_pass'],'page_regret':r.get('page_regret'),
                        'finding_codes':[f['code'] for f in (receipt.get('verification') or {}).get('findings',[])],
                        'run_dir':str(run_dir)})
        if len(execution)!=180: raise ValueError('Expected all 180 registered execution runs')
        arms=['workflow','rules','agent-none','agent-progressive','agent-progressive-ack']
        expected={(t['id'],arm,repeat) for t in fixtures.values() if t['split']=='evaluation'
                  for arm in arms for repeat in range(3)}
        require_matrix(execution,expected,('task_id','arm','repeat'))
        result['execution_contract_audit']={'runs_audited':len(contracts),'all_contracts_pass':all(c['contract_pass'] for c in contracts),
            'fresh_selected_candidates_checked':len(fresh_checks),'fresh_hard_check_failures':sum(not c['hard_pass'] for c in fresh_checks),
            'usage_incomplete_runs':sum(not c['usage_complete'] for c in contracts),'model_usage_events':sum(c['usage_events'] for c in contracts)}
        result['failure_examples']=failures
        result['failure_categories']={}
        for arm in arms:
            counts=defaultdict(int)
            for failure in failures:
                if failure['arm']==arm: counts[failure['category']]+=1
            result['failure_categories'][arm]=dict(counts)
        result['execution_budget_profiles']={}
        for arm,group in audit_by_arm.items():
            usage={k:sum((g['receipt'].get('usage') or {}).get(k) or 0 for g in group) for k in ('tokens_in','tokens_out','cache_read')}
            result['execution_budget_profiles'][arm]={'runs':len(group),'usage_measured_totals':usage,
                'usage_incomplete_runs':sum(not g['contract']['usage_complete'] for g in group),
                'mean_controller_calls':sum(g['receipt']['controller_calls'] for g in group)/len(group),
                'mean_domain_calls':sum(g['receipt']['domain_calls'] for g in group)/len(group),
                'mean_skill_document_loads':sum(g['skill_loads'] for g in group)/len(group),
                'no_modification_runs':sum(g['contract']['modifications']==0 for g in group),
                'acknowledgment_runs':sum(g['contract']['load_acknowledgments']>0 for g in group),
                'mean_decisions_until_first_domain':sum(g['first_domain_after_decisions'] or 0 for g in group)/len(group)}
        result['execution_all']=summarize(execution)
        result['execution_feasible']=summarize([r for r in execution if fixtures[r['task_id']]['expected']=='deliver'])
        result['execution_infeasible']=summarize([r for r in execution if fixtures[r['task_id']]['expected']=='escalate'])
        result['ack_exposure']=[{k:r[k] for k in ['task_id','arm','repeat','success','load_acknowledgments']} for r in execution if r.get('load_acknowledgments')]
        result['page_regret_coverage']={arm: {'available':sum('page_regret' in r for r in execution if r['arm']==arm),
            'total':sum(r['arm']==arm for r in execution)} for arm in sorted({r['arm'] for r in execution})}
    all_usage=[]; missing=0
    for split in (('development',) if stage=='development' else ('development','evaluation')):
        for policy in ('legacy','scope'):
            file=ROOT/f'routing-{split}-{policy}/routing-results.jsonl'
            if file.exists(): all_usage.extend(r.get('usage') for r in rows(file))
    for directory in ([ROOT/'execution-smoke',*sorted(ROOT.glob('execution-evaluation-shard*'))] if stage=='complete' else []):
        if directory.is_dir():
            for path in directory.glob('*/receipt.json'):
                receipt=json.loads(path.read_text(encoding='utf-8'))
                if receipt.get('controller')=='agent': all_usage.append(receipt.get('usage'))
    totals={k:0 for k in ('tokens_in','tokens_out','cache_read')}
    for usage in all_usage:
        if not usage or any(usage.get(k) is None for k in totals): missing+=1
        else:
            for k in totals: totals[k]+=usage[k]
    rates=json.loads(Path('docs/p2-evidence/price-bounds.json').read_text(encoding='utf-8'))
    costs={name:((totals['tokens_in']-totals['cache_read'])*p['input']+totals['cache_read']*p['cached']+totals['tokens_out']*p['output'])/1e6 if not missing else None for name,p in [(n,rates[n]) for n in ('off_peak','peak')]}
    result['usage']={'measured_record_totals':totals,'missing_records':missing,'estimated_usd_bounds':costs,'invoice_usd':None,
                     'note':'At partial stages, in-flight requests and unfinished receipts are not included; estimates use published fixed peak/off-peak rates'}
    result['evidence_hashes']={p.relative_to(ROOT).as_posix():sha(p) for p in sorted(ROOT.rglob('*')) if p.is_file() and p.name in {'summary.json','experiment.json','results.jsonl','routing-results.jsonl'} and (stage=='complete' or ('development' in str(p.parent) or stage=='routing' and 'routing-evaluation-' in str(p.parent)))}
    write_json(ROOT/f'analysis-{stage}.json',result)
    write_json(Path(f'docs/p2b-evidence/{stage}-analysis.json'),{k:v for k,v in result.items() if k!='evidence_hashes'})
    print(json.dumps({k:v for k,v in result.items() if k not in {'evidence_hashes','development_offline','ack_exposure','failure_examples'}},indent=2))
    return result

if __name__=='__main__':
    parser=argparse.ArgumentParser(); parser.add_argument('--stage',choices=['development','routing','complete'],default='complete')
    analyze(parser.parse_args().stage)
