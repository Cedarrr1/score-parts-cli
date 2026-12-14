"""Summarize immutable P2 run files; never modify run receipts or dataset."""
import json
from pathlib import Path

from score_parts.agent_tools import sha, write_json
from score_parts.benchmark import summarize
from score_parts.dataset import validate_dataset


def read_rows(path):
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]


def analyze(root):
    root=Path(root)
    dataset=Path('benchmarks/p2-real-v1')
    validation=validate_dataset(dataset)
    selection=json.loads((root/'description-selection.json').read_text(encoding='utf-8'))
    execution=read_rows(root/'execution-evaluation/results.jsonl')
    if len(execution)!=108:
        raise ValueError('Incomplete execution matrix')
    if len({(r['task_id'],r['arm'],r['repeat']) for r in execution})!=108:
        raise ValueError('Duplicate execution rows')
    task_labels={t['id']:t for t in json.loads((dataset/'tasks.json').read_text(encoding='utf-8'))}
    valid=[r for r in execution if task_labels[r['task_id']]['expected']=='deliver']
    usage=dict(tokens_in=0,tokens_out=0,cache_read=0)
    missing_usage=0
    request_count=0
    for name in ('routing-development','routing-evaluation'):
        rows=read_rows(root/name/'routing-results.jsonl')
        for row in rows:
            request_count+=1
            measured=row.get('usage')
            if not measured or any(measured.get(k) is None for k in usage):
                missing_usage+=1
            else:
                for k in usage: usage[k]+=measured[k]
    for row in execution:
        if row['arm'].startswith('agent') and row['stop_reason']!='input_rejected':
            receipt=json.loads((root/'execution-evaluation'/f"{row['task_id']}-{row['arm']}-{row['repeat']}"/'receipt.json').read_text(encoding='utf-8'))
            request_count+=receipt['controller_calls']
            measured=receipt['usage']
            if not measured or any(measured.get(k) is None for k in usage):
                missing_usage+=1
            else:
                for k in usage: usage[k]+=measured[k]
    rates=json.loads(Path('docs/p2-evidence/price-bounds.json').read_text(encoding='utf-8'))
    costs={}
    for label in ('off_peak','peak'):
        p=rates[label]
        costs[label]=((usage['tokens_in']-usage['cache_read'])*p['input']+usage['cache_read']*p['cached']+usage['tokens_out']*p['output'])/1e6 if not missing_usage else None
    by_arm = {}
    for arm in sorted({r['arm'] for r in execution}):
        group=[r for r in valid if r['arm']==arm]
        totals={k:sum((r.get('usage') or {}).get(k) or 0 for r in group) for k in usage}
        by_arm[arm]={'valid_extraction_runs':len(group), 'usage':totals,
            'mean_domain_calls':sum(r['domain_calls'] for r in group)/len(group),
            'mean_wall_ms':sum(r['wall_ms'] for r in group)/len(group)}
    route_rows=read_rows(root/'routing-evaluation/routing-results.jsonl')
    route_groups={}
    for required in sorted({tuple(r['required']) for r in route_rows}):
        group=[r for r in route_rows if tuple(r['required'])==required]
        route_groups['+'.join(required) or 'unsupported']={'runs':len(group),'exact':sum(r['exact'] for r in group)/len(group)}
    result={'dataset':validation,'description_selection':selection,
        'routing_development':json.loads((root/'routing-development/summary.json').read_text(encoding='utf-8')),
        'routing_evaluation':json.loads((root/'routing-evaluation/summary.json').read_text(encoding='utf-8')),
        'execution_all':summarize(execution), 'execution_valid_extractions':summarize(valid),
        'execution_by_arm':by_arm,'routing_by_required_set':route_groups,
        'api_usage':usage,'controller_requests':request_count,'usage_missing_records':missing_usage,
        'rate_estimated_usd_bounds':costs,'invoice_usd':None,'rates':rates,
        'note':'Exploratory three-work holdout; input rejections reported separately; peak/off-peak estimates are not actual billing',
        'evidence':{str(p.relative_to(root)):sha(p) for p in sorted(root.rglob('*')) if p.is_file() and p.suffix in {'.json','.jsonl','.md'} and p.name!='analysis.json'}}
    write_json(root/'analysis.json',result)
    write_json(Path('docs/p2-evidence/results-20261124.json'),{k:v for k,v in result.items() if k!='evidence'})
    print(json.dumps({'routing':result['routing_evaluation'],'execution':result['execution_all']['arms'],
          'valid_extractions':result['execution_valid_extractions']['arms'],'usage':usage,'estimated_usd_bounds':costs},indent=2))
    return result

if __name__=='__main__':
    analyze('output/p2-v1')
