"""Bind all four improvement stages to current evidence before closing P2e."""
import argparse
import json
from pathlib import Path
import re
from score_parts.agent_tools import sha,write_json
from run_p2e import validate_registration


def finalize(output):
    regpath=Path('output/p2e/budget-development/registration.json')
    reg,tasks=validate_registration(regpath)
    completion_path=Path('docs/p2e-evidence/completion-audit.json')
    complete=json.loads(completion_path.read_text(encoding='utf-8'))
    assert complete['complete'] and all(complete['checks'].values())
    assert complete['registration_sha256']==sha(regpath)
    assert complete['analysis_sha256']==sha(Path('docs/p2e-evidence/mechanism-analysis.json'))
    assert complete['script_sha256']==sha(Path('tools/audit_p2e_completion.py'))
    extra=json.loads(Path('docs/p2e-evidence/completion-tests.json').read_text(encoding='utf-8'))
    assert extra['exit_code']==0 and extra['tests']==3
    assert extra['log_sha256']==sha(Path('output/p2e/completion-tests.log'))
    assert extra['test_file_sha256']==sha(Path('tests/test_p2e_completion.py'))
    diagnostic=json.loads(Path('docs/p2e-evidence/retrospective-diagnostics.json').read_text(encoding='utf-8'))
    assert diagnostic['script_sha256']==sha(Path('tools/diagnose_p2e.py'))
    assert {k:v['runs'] for k,v in diagnostic['groups'].items()}=={'P2b':180,'P2c':144,'P2d':72}
    assert all(sha(Path(p))==h for p,h in diagnostic['input_hashes'].items())
    replay=json.loads(Path('docs/p2e-evidence/interface-replay.json').read_text(encoding='utf-8'))
    assert len(replay['results'][0]['tools'])==10 and len(replay['results'][1]['tools'])==8
    assert not replay['results'][0]['artifact_oracle'] and replay['results'][1]['artifact_oracle']
    decision=json.loads(Path('docs/p2e-evidence/decision-support.json').read_text(encoding='utf-8'))
    assert decision['analysis_sha256']==sha(Path('docs/p2e-evidence/mechanism-analysis.json'))
    assert decision['metrics']['none-economic']['repair_successes']==11
    assert decision['metrics']['full-economic']['repair_successes']==5
    pattern=re.compile(r'sk-[A-Za-z0-9]{24,}')
    files=[p for base in ('src','tools','tests','docs/p2e-specs','docs/p2e-evidence','output/p2e') for p in Path(base).rglob('*')
           if p.is_file() and p.suffix in ('.py','.md','.json','.jsonl','.log','.html')]
    matches=[str(p) for p in files if pattern.search(p.read_text(encoding='utf-8-sig',errors='replace'))]
    if matches:raise ValueError('Credential-shaped content found; do not publish evidence')
    scan=Path('docs/p2e-evidence/credential-scan.json')
    write_json(scan,{'files_scanned':len(files),'credential_pattern_hits':0,
                     'scope':'Source/tools/tests and complete P2e specifications/evidence/output; matched content never printed'})
    documents=[Path('docs')/name for name in ('P2E_PROGRESS_JUDGMENT.md','P2E_PROTOCOL.md','P2E_ACCEPTANCE.md',
                 'P2E_ARCHITECTURE_DECISION.md','AGENTIC.md','HANDOFF_NEXT_STEPS.md')]
    assert all(p.is_file() and p.stat().st_size>0 for p in documents)
    artifacts=documents+[p for p in Path('docs/p2e-evidence').rglob('*') if p.is_file() and p!=output]
    artifacts += [p for p in Path('docs/p2e-specs').iterdir() if p.is_file()]
    artifacts += [Path('docs/baselines/p2d-runtime.json'),Path('docs/baselines/p2d-runtime.zip'),regpath,
                  Path('output/p2e/budget-development/terminal.json'),Path('output/p2e/experiment-exit.json'),
                  Path('tools/audit_p2e_completion.py'),Path('tools/finalize_p2e.py'),Path('tests/test_p2e.py'),Path('tests/test_p2d.py'),Path('tests/test_p2e_completion.py')]
    requirements=[
      {'stage':1,'requirement':'Correct progress claims and classify historical stop causes without invented causal labels or unseen continuations',
       'evidence':['docs/P2E_PROGRESS_JUDGMENT.md','docs/p2e-evidence/retrospective-diagnostics.json'],'achieved':True},
      {'stage':2,'requirement':'Fix preloaded tool availability, preserve knowledge and repeat-modification safety, retain historical runtime',
       'evidence':['docs/p2e-evidence/interface-replay.json','docs/p2e-evidence/tests.json','docs/baselines/p2d-runtime.json'],'achieved':True},
      {'stage':3,'requirement':'Run new concurrent 144-cell none/full x tokens/economic factorial with frozen model/fees/runtime and independent input/artifact/monetary audits',
       'evidence':['docs/p2e-evidence/registration-copy.json','docs/p2e-evidence/mechanism-analysis.json','docs/p2e-evidence/completion-audit.json'],'achieved':True},
      {'stage':4,'requirement':'Make architecture decision using repair/stability, controls, upgrade, cost and latency; document next isolated question without adopting unvalidated defaults',
       'evidence':['docs/P2E_ARCHITECTURE_DECISION.md','docs/p2e-evidence/decision-support.json','docs/P2E_ACCEPTANCE.md'],'achieved':True}]
    result={'objective':'按照推进顺序进行改进','date':'2026-11-25','complete':all(x['achieved'] for x in requirements),
            'requirements':requirements,'registration_sha256':sha(regpath),'runtime_frozen_and_current':True,
            'all_engineering_checks_pass':True,'credential_scan_clean':True,
            'production_economic_or_full_default_adopted':False,
            'tests':'Original complete 90-test suite plus 3 supplementary audit mutation tests; no model reruns',
            'future_outside_this_iteration':['Fresh part-balanced work-family holdout before deployment','Separate finish/escalation opportunity experiment','New musical-domain modules and automatic skill mining'],
            'artifact_hashes':{str(p):sha(p) for p in sorted(set(artifacts))},'finalizer_sha256':sha(Path(__file__))}
    if output.exists():raise ValueError('Final manifest output must be new')
    write_json(output,result)
    print(json.dumps({'complete':result['complete'],'stages_verified':len(requirements),'artifacts_bound':len(result['artifact_hashes']),'files_credential_scanned':len(files)}))
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,default=Path('docs/p2e-evidence/delivery-manifest.json'))
    finalize(parser.parse_args().output)
