"""Final manifest for completed P2g implementation and failed registered experiment."""
import hashlib,json,re,zipfile
from pathlib import Path
from score_parts.agent_tools import sha,write_json
from run_p2g import validate

def read(path):return json.loads(Path(path).read_text(encoding='utf-8'))
root=Path('docs/p2g-evidence');reg=validate('output/p2g/development/registration.json');audit=read(root/'completion-audit.json')
if not audit['complete'] or audit['registered_acceptance_pass'] or not all(audit['checks'].values()):raise ValueError('Completion audit not ready or gate changed')
if audit['script_sha256']!=sha('tools/audit_p2g_completion.py'):raise ValueError('Completion audit changed')
posthoc=read(root/'posthoc-analysis.json')
for path,digest in posthoc['supplementary_scripts'].items():
    if sha(path)!=digest:raise ValueError('Supplementary analysis source drift')
supp=read(root/'supplementary-tests.json')
if supp['tests']!=4 or supp['exit_code'] or supp['script_sha256']!=sha('tests/test_p2g_completion.py') or supp['diagnostic_sha256']!=sha('tools/analyze_p2g_posthoc.py') or supp['posthoc_auditor_sha256']!=sha('tools/audit_p2g_posthoc.py'):raise ValueError('Supplementary tests drift')
archive=Path('docs/baselines/p2g-runtime.zip');manifest=read('docs/baselines/p2g-runtime.json')
if sha(archive)!=manifest['archive_sha256'] or manifest['runtime']!=reg['runtime']:raise ValueError('Current archive mismatch')
with zipfile.ZipFile(archive) as z:
    for p,h in reg['runtime']['files'].items():
        if hashlib.sha256(z.read('score_parts/'+p)).hexdigest()!=h:raise ValueError('Current archive contents drift')
(root/'registration-copy.json').write_bytes(Path('output/p2g/development/registration.json').read_bytes())
files=set()
for folder in [root,Path('docs/p2g-specs')]:files.update(p for p in folder.rglob('*') if p.is_file() and p.name!='delivery-manifest.json')
files.update(Path(p) for p in ['docs/P2G_PROTOCOL.md','docs/P2G_ACCEPTANCE.md','docs/结论-问题-方案-P2g.md','docs/AGENTIC.md','docs/HANDOFF_NEXT_STEPS.md','docs/baselines/p2g-runtime.json','docs/baselines/p2g-runtime.zip','tests/test_p2g.py','tests/test_p2g_completion.py','tools/analyze_p2g_posthoc.py','tools/audit_p2g_posthoc.py','tools/audit_p2g_completion.py','tools/supervise_p2g_completion.py','tools/finalize_p2g.py'])
files.update(Path(p) for p in reg['scripts']);files.update(Path('src/score_parts')/p for p in reg['runtime']['files'])
patterns=[re.compile(rb'sk-[A-Za-z0-9]{20,}'),re.compile(rb'Bearer\s+[A-Za-z0-9_-]{20,}',re.I)]
for p in files:
    if not p.is_file():raise ValueError('Missing deliverable: '+str(p))
    if p.suffix in ['.py','.json','.jsonl','.md','.patch'] and any(rx.search(p.read_bytes()) for rx in patterns):raise ValueError('Credential in deliverable: '+str(p))
output={'classification':'Completed implementation and raw experiment, with registered acceptance rejection preserved','date':'2026-11-25','implementation_complete':True,'raw_matrix_complete':True,
        'registered_acceptance_pass':False,'production_default_changed':False,'cells':144,'requests':audit['requests'],'full_tests':121,'supplementary_tests':4,
        'policy_fee_usd':audit['policy_fee_usd'],'actual_invoice_usd':None,'input_artifact_budget_audits_pass':True,'files':{str(p):sha(p) for p in sorted(files)}}
write_json(root/'delivery-manifest.json',output)
if any(sha(p)!=h for p,h in output['files'].items()):raise ValueError('Delivery drift')
print(json.dumps({k:v for k,v in output.items() if k!='files'},indent=2))
