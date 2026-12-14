"""Retrospective reservation calibration on observed prefixes, never invented continuations."""
import json
from collections import Counter,defaultdict
from pathlib import Path
from score_parts.agent_tools import sha,write_json


def predict(estimate, ratio, prices, output=256):
    ratio=max(0.0,min(1.0,ratio))
    return (estimate*((1-ratio)*prices['input']+ratio*prices['cached'])+output*prices['output'])/1e6


def analyze(output):
    root=Path('output/p2e/budget-development')
    reg=json.loads((root/'registration.json').read_text(encoding='utf-8'))
    prices=reg['spec']['prices'];cap=reg['spec']['cost_limit_usd']
    rows=[json.loads(x) for x in (root/'results.jsonl').read_text(encoding='utf-8').splitlines()]
    hashes={str(root/'registration.json'):sha(root/'registration.json'),str(root/'results.jsonl'):sha(root/'results.jsonl')}
    observed=[];frontiers=[];summary={}
    for row in rows:
        f=Path(row['run_dir']);path=f/'events.jsonl';hashes[str(path)]=sha(path)
        events=[json.loads(x) for x in path.read_text(encoding='utf-8').splitlines()]
        last_ratio=0;cache=inputs=0;cost=0;context=None
        blocked={};prefix_candidates={k:False for k in ['miss','last_hit','cumulative_hit']}
        evidence=set()
        for e in events:
            kind=e['event_type']
            ratios={'miss':0,'last_hit':last_ratio,'cumulative_hit':cache/inputs if inputs else 0}
            if kind=='model_context':
                estimates={k:predict(e['input_estimate'],v,prices) for k,v in ratios.items()}
                if row['budget_mode']=='economic':
                    for policy,value in estimates.items():
                        if policy not in blocked and value>cap-cost:blocked[policy]=e['turn']
                context={'ratios':ratios,'estimates':estimates,'turn':e['turn'],'request_index':sum(1 for r in observed if r['run_dir']==str(f))+1}
            elif kind=='model_usage':
                if context is None:raise ValueError('Usage without context')
                actual_input=((e['tokens_in']-e['cache_read'])*prices['input']+e['cache_read']*prices['cached'])/1e6
                actual_cost=actual_input+e['tokens_out']*prices['output']/1e6
                observed.append({'run_dir':str(f),'arm':row['arm'],'task_id':row['task_id'],'repeat':row['repeat'],
                                 'request_index':context['request_index'],'actual_input_usd':actual_input,
                                 'input_cost_estimates':{k:v-256*prices['output']/1e6 for k,v in context['estimates'].items()},
                                 'prior_ratios':context['ratios'],'actual_cache_ratio':e['cache_read']/e['tokens_in'] if e['tokens_in'] else 0})
                cost+=actual_cost;cache+=e['cache_read'];inputs+=e['tokens_in']
                last_ratio=e['cache_read']/e['tokens_in'] if e['tokens_in'] else 0
                context=None
            elif kind=='tool_result' and e['tool_ok']:
                for a in e['result'].get('artifacts',[]):
                    v=a.get('verification')
                    if v and v['hard_pass'] and not any(x['code']!='page_turn_review' for x in v['findings']):
                        evidence.add(a['id'])
                        for policy in prefix_candidates:
                            if policy not in blocked:prefix_candidates[policy]=True
            elif kind=='budget_guard' and e['cause']=='cost_request_estimate':
                if abs((cap-cost)-e['remaining_usd'])>1e-10:raise ValueError('Guard account mismatch')
                costs={k:predict(e['input_estimate'],v,prices) for k,v in ratios.items()}
                assert costs['miss']>e['remaining_usd']
                frontiers.append({'task_id':row['task_id'],'arm':row['arm'],'repeat':row['repeat'],'stratum':row['stratum'],
                                  'observed_success':row['success'],'remaining_usd':e['remaining_usd'],
                                  'prior_ratios':ratios,'reservation_estimates':costs,
                                  'next_request_would_be_admitted':{k:v<=e['remaining_usd'] for k,v in costs.items()},
                                  'next_action':None,'additional_request_count':None,'counterfactual_success':None,
                                  'known_valid_candidate_in_observed_prefix':bool(evidence)})
        if row['budget_mode']=='economic':
            row_summary={'observed_prefix_candidate':prefix_candidates,'earlier_block_turns':blocked}
            summary[str(f)]=row_summary
    metrics={}
    for policy in ['miss','last_hit','cumulative_hit']:
        errors=[q['input_cost_estimates'][policy]-q['actual_input_usd'] for q in observed]
        metrics[policy]={'observed_requests':len(errors),'mean_absolute_input_usd_error':sum(abs(v) for v in errors)/len(errors),
                         'underestimated_input_requests':sum(v < -1e-12 for v in errors),
                         'newly_admissible_frontier_requests':sum(q['next_request_would_be_admitted'][policy] for q in frontiers),
                         'newly_admissible_failed_repair_frontiers':sum(q['next_request_would_be_admitted'][policy] and not q['observed_success'] and q['stratum']=='feasible_repair' for q in frontiers)}
    assert len(observed)==725 and len(frontiers)==47
    assert all(sha(Path(p))==h for p,h in hashes.items())
    result={'classification':'Retrospective offline calibration. Observed path only; no causal success estimate, no model calls.',
            'script_sha256':sha(Path(__file__)),'definitions':{'miss':'ratio0; current registered policy',
            'last_hit':'Previous measured request cache_read/tokens_in, first request0; strictly past information',
            'cumulative_hit':'Sum previous cache_read / sum previous input, first request0',
            'heldout_evaluation':'None; descriptive on previously inspected P2e; no tuning or adoption claim'},
            'metrics':metrics,'frontiers':frontiers,'request_predictions':observed,'observed_prefix_summaries':summary,
            'input_hashes':hashes,'decision':'Do not enable cache-rate reservation by default: uncertain future cache and no observed continuation beyond guards. Monetary post-return cap remains necessary and cannot undo already incurred provider fees.'}
    if output.exists():raise ValueError('Output must be new')
    write_json(output,result);print(json.dumps(metrics,indent=2))
    return result


if __name__=='__main__':
    p=Path('docs/p2f-evidence');p.mkdir(exist_ok=True)
    analyze(p/'reservation-calibration.json')
