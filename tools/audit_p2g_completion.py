"""Post-execution P2g delivery audit, separate from pre-registered analysis."""
import hashlib,json,re,zipfile
from collections import Counter
from pathlib import Path
from score_parts.agent_tools import sha,write_json
from run_p2g import validate


def read(path):return json.loads(Path(path).read_text(encoding='utf-8'))
def audit():
    root=Path('output/p2g/development');evidence=Path('docs/p2g-evidence');reg=validate(root/'registration.json');a=read(evidence/'posthoc-analysis.json')
    if read('output/p2g/experiment-exit.json')['exit_code']==0 or a['matrix_cells']!=144 or not a['input_artifact_budget_audits_pass'] or a['registered_acceptance_pass']:raise ValueError('Incomplete experiment or registered rejection not preserved')
    if read(root/'terminal.json')['completed']!=144 or read(root/'terminal.json')['errors']:raise ValueError('Missing raw cells')
    if read('output/p2g/posthoc-exit.json')['exit_code']!=0:raise ValueError('Supplementary audit incomplete')
    if 'Execution error retained' not in Path('output/p2g/experiment.log').read_text(encoding='utf-8',errors='replace'):raise ValueError('Expected frozen analyzer failure not recorded')
    if len(a['bootstrap_checks'])!=36 or len(a['audits'])!=144 or sum(x['contexts'] for x in a['audits'])!=a['model_requests']:raise ValueError('Incomplete audit coverage')
    if any(sha(p)!=h for p,h in a['input_hashes'].items()):raise ValueError('Input hash drift')
    if sha(evidence/'cost-ledger.json')!=a['cost_ledger_sha256']:raise ValueError('Cost ledger drift')
    ld=read(evidence/'cost-ledger.json')
    if ld['requests']!=a['model_requests'] or ld['cells']!=144:raise ValueError('Cost accounting coverage')
    for p,h in ld['input_hashes'].items():
        if sha(p)!=h:raise ValueError('Ledger input drift')
    offline=read(evidence/'offline-signatures.json')
    if any(sha(p)!=h for p,h in offline['input_hashes'].items()):raise ValueError('Historical diagnostics changed')
    historical={}
    for stage in ['p2c','p2e','p2f']:
        paths=[Path(f'docs/{stage}-evidence/mechanism-analysis.json')] if stage!='p2f' else [Path('docs/p2f-evidence/bridge_finish-analysis.json'),Path('docs/p2f-evidence/representation-analysis.json')]
        files=0
        for path in paths:
            old=read(path)
            for p,h in old['input_hashes'].items():
                if sha(p)!=h:raise ValueError('Historical evidence changed: '+p)
                files+=1
        historical[stage]={'verified_input_files':files,'analysis_sha256':{str(p):sha(p) for p in paths}}
    archive=Path('docs/baselines/p2f-runtime.zip');manifest=read('docs/baselines/p2f-runtime.json')
    if sha(archive)!=manifest['archive_sha256']:raise ValueError('P2f archive drift')
    with zipfile.ZipFile(archive) as z:
        for p,h in manifest['runtime']['files'].items():
            if hashlib.sha256(z.read('score_parts/'+p.replace(chr(92),'/'))).hexdigest()!=h:raise ValueError('P2f archived source mismatch')
    tests=read(evidence/'tests.json')
    if tests['exit_code'] or tests['tests']!=121 or sha('output/p2g/tests.log')!=tests['log_sha256']:raise ValueError('Tests not complete')
    patterns=[re.compile(rb'sk-[A-Za-z0-9]{20,}'),re.compile(rb'Bearer\s+[A-Za-z0-9_-]{20,}',re.I)];scan=0
    for folder in [Path('output/p2g'),evidence,Path('docs/p2g-specs')]:
        for p in folder.rglob('*'):
            if p.is_file() and p.suffix in ['.json','.jsonl','.log','.md']:
                if any(rx.search(p.read_bytes()) for rx in patterns):raise ValueError('Credential found: '+str(p))
                scan+=1
    from analyze_p2g_posthoc import validate_blocked_proposal
    from score_parts.repair import system_prompt
    supplement=read(evidence/'supplementary-tests.json')
    if supplement['tests']!=4 or supplement['exit_code'] or supplement['script_sha256']!=sha('tests/test_p2g_completion.py') or supplement['diagnostic_sha256']!=sha('tools/analyze_p2g_posthoc.py'):raise ValueError('Supplementary checks drift')
    protections=Counter();false_completions=unnecessary=0;blocked=[]
    for r in a['rows']:
        folder=Path(r['run_dir']);p=read(folder/'plan.json');history=read(folder/'transcript.json')
        if history[0]['system']!=system_prompt(p['part_id']):raise ValueError('None prompt changed')
        if r['stop_reason']=='tool_error':blocked.append({'task_id':r['task_id'],'repeat':r['repeat'],'arm':r['arm'],**validate_blocked_proposal(folder)})
        if r['stop_reason']=='verified_complete' and not r['geometric_pass']:false_completions+=1
        if r['stratum']=='initially_satisfied' and r['modification_started']:unnecessary+=1
        protections[r['stop_reason']]+=1
    if false_completions or unnecessary:raise ValueError('Completion or control regression')
    output={'classification':'Post-execution independent completion audit, no new model calls or registration amendments','complete':True,'registered_acceptance_pass':False,'input_artifact_budget_audits_pass':True,'date':'2026-11-25',
            'cells':144,'requests':a['model_requests'],'full_tests':121,'policy_fee_usd':a['policy_fee_usd'],'actual_invoice_usd':None,
            'checks':{'frozen_code_specs_data':True,'all144cells':True,'actual_inputs_and_all_observed_candidates':True,'budgets_and_usage':True,'same_bootstrap_except_timestamps':True,
                      'old_evidence_and_archive_unchanged':True,'tests121_plus4supplementary':True,'registered_rejection_preserved':True,'no_false_completion_or_unnecessary_control_change':True,'no_credentials_in_scanned_outputs':True},
            'historical':historical,'stop_reasons':dict(protections),'holdout_nomination':a['holdout_nomination'],'credential_files_scanned':scan,
            'registration_sha256':sha(root/'registration.json'),'posthoc_analysis_sha256':sha(evidence/'posthoc-analysis.json'),'cost_ledger_sha256':sha(evidence/'cost-ledger.json'),
            'script_sha256':sha(__file__),'blocked_model_proposals':blocked,'production_default_changed':False}
    write_json(evidence/'completion-audit.json',output);print(json.dumps({k:output[k] for k in ['complete','cells','requests','full_tests','policy_fee_usd','holdout_nomination']},indent=2));return output

if __name__=='__main__':audit()
