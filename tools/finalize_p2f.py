"""Freeze final P2f deliverables without changing trial registrations or runtime."""
import json,re
from pathlib import Path
from score_parts.agent_tools import sha,write_json
from run_p2f import validate_registration

root=Path('docs/p2f-evidence');audit=json.loads((root/'completion-audit.json').read_text(encoding='utf-8'))
assert audit['complete'] and audit['cells']==180 and audit['requests']==842 and all(audit['checks'].values())
assert audit['script_sha256']==sha('tools/audit_p2f_completion.py')
assert all(sha(p)==h for p,h in audit['input_hashes'].items())
assert not audit['finish_exposures'] and audit['finish_effect_interpretation']['benefit_identified'] is False
summary=audit['new_condition_summary']
for arm,successes in [('p2c-none',12),('p2e-none',7),('validated-none',10),('duplicate-full',0),('system-full',4)]:
    assert summary[arm]['feasible_repair']['successes']==successes
    assert summary[arm]['initially_satisfied']['successes']==6 and summary[arm]['initially_satisfied']['modification_started']==0
    assert summary[arm]['bounded_infeasible']['successes']==0
for group in ['bridge_finish','representation']:
    p=Path('output/p2f')/group/'registration.json';validate_registration(p)
    (root/(group+'-registration.json')).write_bytes(p.read_bytes())
one=Path('docs/结论-问题-方案-P2f.md').read_text(encoding='utf-8')
assert all('## '+name in one for name in ['结论','问题','方案','边界与资产'])
files=set()
for folder in [root,Path('docs/p2f-specs')]:files.update(p for p in folder.rglob('*') if p.is_file() and p.name!='delivery-manifest.json')
files.update(Path(p) for p in ['docs/P2F_PROTOCOL.md','docs/P2F_ACCEPTANCE.md','docs/P2F_SECTION10_PATCH.md','docs/结论-问题-方案-P2f.md','docs/AGENTIC.md','docs/HANDOFF_NEXT_STEPS.md','docs/baselines/p2f-runtime.json','docs/baselines/p2f-runtime.zip','tests/test_p2f.py','tools/audit_p2f_completion.py','tools/finalize_p2f.py'])
reg=json.loads((root/'bridge_finish-registration.json').read_text(encoding='utf-8'))
files.update(Path(p) for p in reg['scripts'])
files.update(Path('src/score_parts')/name for name in reg['runtime']['f']['files'])
patterns=[re.compile(rb'sk-[A-Za-z0-9]{20,}'),re.compile(rb'Bearer\s+[A-Za-z0-9_-]{20,}',re.I)]
for p in files:
    assert p.is_file()
    if p.suffix in ['.json','.jsonl','.md','.py','.patch']:
        assert not any(rx.search(p.read_bytes()) for rx in patterns),str(p)
fees=sum(audit['standardized_fee_usd_by_arm'].values())
manifest={'classification':'Post-execution deliverable manifest, not a registration amendment','complete':True,'date':'2026-11-25','cells':180,'requests':842,'full_tests':104,
    'standardized_fee_usd':fees,'actual_invoice_usd':None,'all_checks_pass':True,'files':{str(p):sha(p) for p in sorted(files)},
    'adoption':{'full_default_changed':False,'finish_default_changed':False,'cache_rate_reservation_enabled':False,'desktop_integrated':False,'explicit_product_cli_profile':True},
    'original_user_documents':'Not found; separate one-page and section10 supplements supplied; originals not claimed edited'}
write_json(root/'delivery-manifest.json',manifest)
assert all(sha(p)==h for p,h in manifest['files'].items())
print(json.dumps({'complete':True,'cells':180,'requests':842,'tests':104,'standardized_usd':fees,'delivered_files':len(files)},indent=2))
