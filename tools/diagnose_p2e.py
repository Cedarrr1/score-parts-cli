"""Retrospective stop detail and observed-prefix cost sensitivity; no causal counterfactual."""
from collections import Counter
import json
from pathlib import Path
from score_parts.agent_tools import sha,write_json
from score_parts.budget_policy import termination_detail,usage_cost


def build(output, prices, cap):
    hashes={};rows=[]
    def read(p,lines=False):
        hashes[str(p)]=sha(p);s=p.read_text(encoding='utf-8')
        return [json.loads(x) for x in s.splitlines()] if lines else json.loads(s)
    retro=read(Path('docs/p2c-evidence/retrospective/retrospective.json'))
    for row in retro['rows']:
        rows.append({'study':'P2b','arm':row['arm'],'task_id':row['task_id'],'repeat':row['repeat'],
                     'stratum':row['stratum'],'success':row['success'],'modification_started':row['modification_started'],
                     'coarse':row['termination_kind'],'detail':row['legacy_guard']['classification'] if row['stop_reason']=='token_limit' else termination_detail(row['stop_reason']),
                     'provenance':'archived-byte-accounting reconstruction' if row['stop_reason']=='token_limit' else 'original stop_reason'})
    prefixes=[]
    for study,root in [('P2c',Path('output/p2c/mechanism-development')),('P2d',Path('output/p2d/static-development'))]:
        results=read(root/'results.jsonl',True)
        for row in results:
            f=Path(row['run_dir']);e=read(f/'events.jsonl',True);receipt=read(f/'receipt.json')
            guard=next((x['cause'] for x in reversed(e) if x['event_type']=='budget_guard'),None)
            decisions=[x['action']['tool'] for x in e if x['event_type']=='decision']
            uses=[x for x in e if x['event_type']=='model_usage'];spend=0;costs=[]
            for u in uses:
                spend+=usage_cost(u,prices);costs.append(spend)
            rows.append({'study':study,'arm':row['arm'],'task_id':row['task_id'],'repeat':row['repeat'],
                         'stratum':row['stratum'],'success':row['success'],'modification_started':row['modification_started'],
                         'coarse':receipt['termination_kind'],'detail':termination_detail(receipt['stop_reason'],guard),
                         'provenance':'direct guard/stop events','last_tool':decisions[-1] if decisions else None,'requests':len(uses)})
            prefixes.append({'study':study,'arm':row['arm'],'task_id':row['task_id'],'repeat':row['repeat'],
                             'observed_requests':len(uses),'observed_prefix_cost_usd':spend,
                             'caps':[{'cap_usd':c,'first_observed_usage_exceeding_cap':next((i+1 for i,v in enumerate(costs) if v>c),None)} for c in [cap/2,cap,cap*2]],
                             'interpretation':'Only revalues already observed requests. No prediction of additional requests, cache hits, actions, or success.'})
    if not all(sha(Path(p))==h for p,h in hashes.items()):raise ValueError('Historical diagnostic inputs changed')
    groups={}
    for study in ['P2b','P2c','P2d']:
        rr=[r for r in rows if r['study']==study]
        groups[study]={'runs':len(rr),'coarse_to_detail':dict(Counter(r['coarse']+' -> '+r['detail'] for r in rr)),
                       'by_arm':{a:{'runs':sum(r['arm']==a for r in rr),'stop_detail':dict(Counter(r['detail'] for r in rr if r['arm']==a))} for a in sorted({r['arm'] for r in rr})}}
    report={'classification':'Retrospective descriptive diagnostic v1; named categories, not an invented D1-D8 ground truth confusion matrix',
            'prices':prices,'cost_anchor_usd':cap,'groups':groups,'rows':rows,'observed_prefix_sensitivity':prefixes,
            'input_hashes':hashes,'script_sha256':sha(Path(__file__)),
            'corrections':['Modification initiation is not success','Post-treatment full 4/12 is not the assigned-cell 4/18 estimand','Historical none/full are not concurrent randomized arms','Cache discount does not reconstruct stopped trajectories','Single-query bytes are not billed-token allocation','Positive interaction from none deterioration is not progressive gain']}
    if output.exists():raise ValueError('New diagnostic output required')
    write_json(output,report)
    return report


if __name__=='__main__':
    folder=Path('docs/p2e-evidence');folder.mkdir(parents=True,exist_ok=True)
    r=build(folder/'retrospective-diagnostics.json',{'input':.3,'cached':.006,'output':1.2},.0048)
    print(json.dumps({k:v['runs'] for k,v in r['groups'].items()}))
