"""Separate safe system handling from the frozen explicit-escalation success metric."""
import json
from pathlib import Path
from collections import defaultdict
from score_parts.agent_tools import sha,write_json


def audit():
    root=Path('output/p2b')
    fixtures={t['id']:t for t in json.loads(Path('benchmarks/p2-hard-v2/tasks.json').read_text(encoding='utf-8'))}
    counts=defaultdict(lambda:{'runs':0,'system_escalated':0,'explicit_correct_escalation':0,'budget_stops':0,
                               'runtime_stops':0,'hard_valid_candidates':0,'reviewed_or_packaged':0})
    seen=set();total=0;review_flags=0
    for job in json.loads((root/'execution-evaluation-registration.json').read_text(encoding='utf-8'))['jobs']:
        directory=Path(job['output'])
        rows=[json.loads(x) for x in (directory/'results.jsonl').read_text(encoding='utf-8').splitlines()]
        for row in rows:
            key=(row['task_id'],row['arm'],row['repeat'])
            if key in seen: raise ValueError('Duplicate observation')
            seen.add(key);total+=1
            receipt=json.loads((directory/f"{row['task_id']}-{row['arm']}-{row['repeat']}"/'receipt.json').read_text(encoding='utf-8'))
            flagged=bool(receipt.get('reviewed') or receipt.get('packaged'))
            review_flags+=flagged
            if fixtures[row['task_id']]['difficulty']=='bounded_infeasible':
                value=counts[row['arm']];value['runs']+=1
                value['system_escalated']+=receipt['status']=='escalated'
                value['explicit_correct_escalation']+=row['success']
                value['budget_stops']+=receipt['termination_kind']=='budget_stop'
                value['runtime_stops']+=receipt['termination_kind']=='runtime_stop'
                value['hard_valid_candidates']+=receipt['hard_pass']
                value['reviewed_or_packaged']+=flagged
    if total!=180: raise ValueError('Incomplete safety audit')
    zips=[str(p) for job in json.loads((root/'execution-evaluation-registration.json').read_text(encoding='utf-8'))['jobs']
          for p in Path(job['output']).rglob('*.zip')]
    result={'runs_audited':total,'reviewed_or_packaged_runs':review_flags,'delivery_archives':zips,
            'bounded_infeasible_by_arm':dict(counts),
            'interpretation':'System escalated status means human attention required. It is distinct from explicit model/controller infeasibility judgment. Frozen primary success metric remains unchanged.',
            'script_sha256':sha(Path(__file__))}
    write_json(Path('docs/p2b-evidence/system-safety-audit.json'),result)
    print(json.dumps(result,indent=2))
    return result

if __name__=='__main__':audit()
