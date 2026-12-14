"""Reenact a previously recorded duplicate skill load on the real old source.
This is deterministic fault-recovery engineering evidence, never model-effectiveness data.
"""
import json
from pathlib import Path
from score_parts.agent import run,ReplayController
from score_parts.agent_tools import sha,write_json
from score_parts.agent_bundle import resolve_source
from score_parts.benchmark import oracle
from score_parts.dataset import validate_dataset


def reproduce():
    old=Path('output/p2-v1/execution-evaluation/ossq-w04-p4-agent-progressive-1')
    plan=json.loads((old/'plan.json').read_text(encoding='utf-8'))
    source,_=resolve_source(plan)
    events=[json.loads(x) for x in (old/'events.jsonl').read_text(encoding='utf-8').splitlines()]
    recorded=[x['action'] for x in events if x['event_type']=='decision']
    if len(recorded)!=2 or recorded[0]!=recorded[1] or recorded[0]['tool']!='load_skill':
        raise ValueError('Recorded fault is not the duplicate-load case')
    # A fixed, declared continuation proves runtime recovery only, not what a live model would choose.
    continuation=[{'tool':'extract_part'}, {'tool':'render_part','arguments':{'candidate_id':'c000'}}, {'tool':'finish'}]
    actions=recorded+continuation
    target=Path('output/p2b/recorded-fault-replay')
    target.mkdir(parents=True,exist_ok=False)
    results=[]
    for policy in ('strict','idempotent'):
        directory=target/policy
        receipt=run(source,plan['part_id'],directory,controller='agent',skill_mode='progressive',
                    adapter=ReplayController(actions),load_policy=policy,variant='D2')
        results.append({'load_policy':policy,'status':receipt['status'],'stop_reason':receipt['stop_reason'],
                        'hard_pass':receipt['hard_pass'],'geometric_pass':receipt['geometric_pass'],
                        'load_acknowledgments':receipt['load_acknowledgments'],'controller_calls':receipt['controller_calls'],
                        'receipt_sha256':sha(directory/'receipt.json')})
    report={'classification':'Deterministic engineering replay; not a live model trial and not added to frozen evaluation matrix',
        'source_sha256':sha(source),'old_events_sha256':sha(old/'events.jsonl'),
        'new_runtime_freeze':validate_dataset('benchmarks/p2-hard-v2')['freeze_sha256'],
        'recorded_actions':recorded,'fixed_continuation':continuation,'results':results,
        'limitation':'The continuation is scripted identically in both arms; live model behavior after acknowledgment remains unproven if natural exposure is absent.'}
    write_json(target/'replay-report.json',report)
    write_json(Path('docs/p2b-evidence/recorded-fault-replay.json'),report)
    print(json.dumps(results,indent=2))

if __name__=='__main__': reproduce()
