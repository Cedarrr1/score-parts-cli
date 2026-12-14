"""Zero-model descriptive evidence signatures from archived initial verification."""
from collections import Counter,defaultdict
from pathlib import Path
import json
from score_parts.repair import classify_failure
from score_parts.agent_tools import sha,write_json

def diagnose(output):
    root=Path('output/p2f/bridge_finish');rows=[json.loads(s) for s in (root/'results.jsonl').read_text(encoding='utf-8').splitlines()]
    tasks={t['id']:t for t in json.loads(Path('benchmarks/p2-hard-v2/tasks.json').read_text(encoding='utf-8')) if t['split']=='development'}
    records=[];hashes={str(root/'results.jsonl'):sha(root/'results.jsonl')};cross=defaultdict(Counter)
    for row in rows:
        if row['arm']!='p2c-none' or row['repeat']!=0:continue
        path=Path(row['run_dir'])/'events.jsonl';hashes[str(path)]=sha(path)
        events=[json.loads(s) for s in path.read_text(encoding='utf-8').splitlines()]
        initial=next(e for e in events if e['event_type']=='tool_result' and e['tool_name']=='render_part' and e['tool_ok'] and not e['arguments'].get('dry_run'))['result']['artifacts'][0]
        sig=classify_failure(initial['verification']);task=tasks[row['task_id']]
        cross[sig][task['difficulty']]+=1
        records.append({'task_id':row['task_id'],'signature':sig,'finding_codes':sorted({x['code'] for x in initial['verification']['findings'] if x['code']!='page_turn_review'}),'difficulty_for_analysis_only':task['difficulty'],'expected_for_analysis_only':task['expected'],'evidence_sha256':sha(path)})
    if len(records)!=12:raise ValueError('Missing task')
    if output.exists():raise ValueError('Output exists')
    result={'classification':'Descriptive archived initial evidence only, no synthetic hybrid success estimate or model calls','tasks':12,'signature_counts':dict(Counter(r['signature'] for r in records)),
            'signature_by_difficulty':{s:dict(c) for s,c in cross.items()},'records':records,'input_hashes':hashes,'classifier_version':'failure-signature-v1','script_sha256':sha(__file__)}
    assert all(sha(p)==h for p,h in hashes.items());write_json(output,result);print(json.dumps(result['signature_counts']))

if __name__=='__main__':
    p=Path('docs/p2g-evidence');p.mkdir(exist_ok=True);diagnose(p/'offline-signatures.json')
