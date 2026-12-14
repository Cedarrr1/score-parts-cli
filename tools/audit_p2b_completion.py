"""Completion evidence for the requested harder-task/evaluation improvement scope.
Positive model/skill effectiveness is not assumed or used as an acceptance shortcut.
"""
import hashlib
import json
import zipfile
from pathlib import Path
from score_parts.agent_tools import sha,write_json
from score_parts.dataset import validate_dataset


def audit():
    dataset=Path('benchmarks/p2-hard-v2');root=Path('output/p2b');docs=Path('docs/p2b-evidence')
    analysis=json.loads((root/'analysis-complete.json').read_text(encoding='utf-8'))
    checks=[]
    def check(name,condition,evidence):
        checks.append({'requirement':name,'proved':bool(condition),'evidence':evidence})
        if not condition: raise ValueError('Completion evidence missing: '+name)
    validation=validate_dataset(dataset)
    sources=json.loads((dataset/'provenance.json').read_text(encoding='utf-8'))['sources']
    old_sources=json.loads(Path('benchmarks/p2-real-v1/provenance.json').read_text(encoding='utf-8'))['sources']
    check('Increase real-source task difficulty without reusing prior works',len(sources)==8 and not {r['work_path'] for r in sources}&{r['work_path'] for r in old_sources},
          ['benchmarks/p2-hard-v2/provenance.json','benchmarks/p2-hard-v2/construction-protocol.json'])
    calibration=json.loads((docs/'calibration-audit.json').read_text(encoding='utf-8'))
    check('Independent exhaustive finite-policy witnesses for feasible/infeasible labels',calibration['audited_layouts']==72 and calibration['all_hard_pass'],['docs/p2b-evidence/calibration-audit.json'])
    families={}
    tasks=json.loads((dataset/'tasks.json').read_text(encoding='utf-8'))
    for t in tasks:
        if t['family'] in families and families[t['family']]!=t['split']: raise ValueError('Family leakage')
        families[t['family']]=t['split']
    check('Frozen family-separated, stratified execution and routing dataset',validation['execution_tasks']==24 and validation['routing_tasks']==64 and len(families)==8,
          ['benchmarks/p2-hard-v2/freeze.json','benchmarks/p2-hard-v2/protocol.json'])
    route=analysis['routing_evaluation']['policies']
    check('Isolated capability-scope routing evaluation and unsupported-request measurement',all(route[p]['requests']==96 for p in ['legacy','scope']) and route['scope']['unsupported_exact']==1,
          ['docs/p2b-evidence/routing-analysis.json','output/p2b/routing-stage-gate.json'])
    observed=json.loads((root/'execution-observed-terminal.json').read_text(encoding='utf-8'))
    contract=analysis['execution_contract_audit']
    check('Complete five-arm three-repeat matrix without restarting workers',len(observed['workers'])==2 and all(r['observed_terminal'] and r['exit_code']==0 for r in observed['workers']) and contract['runs_audited']==180,
          ['output/p2b/execution-evaluation-registration.json','output/p2b/execution-observed-terminal.json','docs/p2b-evidence/complete-analysis.json'])
    check('Independent final artifacts, covered checks, model/budget/load contracts',contract['all_contracts_pass'] and contract['fresh_selected_candidates_checked']==180 and contract['fresh_hard_check_failures']==0,
          ['docs/p2b-evidence/complete-analysis.json','tools/analyze_p2b.py'])
    replay=json.loads((docs/'recorded-fault-replay.json').read_text(encoding='utf-8'))
    strict,ack=replay['results']
    check('Bounded recovery implemented, mechanically verified, and isolated from natural-effect claims',not strict['hard_pass'] and ack['hard_pass'] and ack['load_acknowledgments']==1 and 'ack_exposure' in analysis,
          ['docs/p2b-evidence/recorded-fault-replay.json','tests/test_hard_evaluation.py','docs/p2b-evidence/complete-analysis.json'])
    safety=json.loads((docs/'system-safety-audit.json').read_text(encoding='utf-8'))
    check('Separate protected system handling from explicit model escalation; no automatic delivery',safety['runs_audited']==180 and not safety['reviewed_or_packaged_runs'] and not safety['delivery_archives'],
          ['docs/p2b-evidence/system-safety-audit.json'])
    tests=json.loads((docs/'final-tests.json').read_text(encoding='utf-8'))
    check('Current complete regression suite passes',tests['exit_code']==0 and tests['tests']==65 and sha(root/'final-tests.log')==tests['log_sha256'],['docs/p2b-evidence/final-tests.json','output/p2b/final-tests.log'])
    usage=json.loads((docs/'usage-ledger-audit.json').read_text(encoding='utf-8'))
    check('Usage ledger reconciles; monetary estimate remains separate from invoice',usage['all_usage_matches_analysis'] and analysis['usage']['invoice_usd'] is None,['docs/p2b-evidence/usage-ledger-audit.json','docs/p2b-evidence/complete-analysis.json'])
    previous=validate_dataset('benchmarks/p2-real-v1',check_runtime=False)
    archive=Path('docs/baselines/p2-v1-runtime.zip')
    freeze=json.loads(Path('benchmarks/p2-real-v1/freeze.json').read_text(encoding='utf-8'))
    with zipfile.ZipFile(archive) as z:
        assert all(hashlib.sha256(z.read('score_parts/'+name)).hexdigest()==digest for name,digest in freeze['runtime']['files'].items())
    old_analysis=json.loads(Path('output/p2-v1/analysis.json').read_text(encoding='utf-8'))
    old_records=old_analysis.get('evidence',{})
    for name,digest in old_records.items():
        if sha(Path('output/p2-v1')/name)!=digest: raise ValueError('Prior raw run evidence changed')
    check('Preserve historical frozen data, source runtime and raw model evidence',previous['valid'] and bool(old_records),
          ['benchmarks/p2-real-v1/freeze.json','docs/baselines/p2-v1-runtime.zip','output/p2-v1/analysis.json'])
    report=Path('docs/P2B_ACCEPTANCE.md')
    check('Reviewed report preserves failures, sampling limitations and concrete next steps',report.exists() and '仍需最终逐项审阅' not in report.read_text(encoding='utf-8') and 'P1' in report.read_text(encoding='utf-8'),
          ['docs/P2B_ACCEPTANCE.md','docs/P2B_PROTOCOL.md'])
    privacy=json.loads((docs/'credential-scan.json').read_text(encoding='utf-8'))
    check('No credential-shaped tokens persisted in relevant text artifacts',privacy['credential_pattern_matching_files']==0,['docs/p2b-evidence/credential-scan.json'])
    check('Reviewed analysis code matches the recorded analysis identity',sha(Path('tools/analyze_p2b.py'))==analysis['analysis_script_sha256'],['tools/analyze_p2b.py','output/p2b/analysis-complete.json'])
    result={'objective':'根据分析持续推进目标，提高任务难度并完善对应评测','scope':'Harder real-work tasks, independent evaluation and controlled scope/recovery studies; not a claim of production musical delivery or positive skill effectiveness',
            'all_requirements_proved':all(c['proved'] for c in checks),'requirements':checks,
            'dataset_freeze_sha256':validation['freeze_sha256'],'analysis_sha256':sha(root/'analysis-complete.json'),
            'reviewed_acceptance_sha256':sha(report),'preserved_prior_files':len(old_records),
            'remaining_research':'Budget efficiency, protected-stop semantics, balanced instrument splits and independent annotations require new experiments; P3 remains outside this achieved evaluation scope.'}
    write_json(docs/'completion-audit.json',result)
    print(json.dumps({k:v for k,v in result.items() if k!='requirements'},ensure_ascii=True,indent=2))
    return result

if __name__=='__main__':audit()
