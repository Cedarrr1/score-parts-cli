"""Frozen-spec retrospective P2b diagnostics; no model, renderer, or historical edits."""
import ast
import json
import zipfile
from pathlib import Path
from score_parts.agent import control_schemas
from score_parts.agent_tools import sha, write_json
from score_parts.dataset import validate_dataset
from score_parts.diagnostics import STRATA, run_metrics, reconstruct_legacy_guard, stratified_summary

SPECS = Path('docs/p2c-specs')


def validate_specs():
    frozen = json.loads((SPECS / 'freeze.json').read_text(encoding='utf-8'))
    actual = {p.name for p in SPECS.glob('*.json') if p.name != 'freeze.json'}
    if actual != set(frozen['files']):
        raise ValueError('Specification file set changed')
    for name, expected in frozen['files'].items():
        if sha(SPECS / name) != expected:
            raise ValueError('Frozen specification changed: ' + name)
    return frozen


def analyze(output):
    validate_specs()
    dataset = Path('benchmarks/p2-hard-v2')
    validation = validate_dataset(dataset, check_runtime=False)
    spec = json.loads((SPECS / 'retrospective.json').read_text(encoding='utf-8'))
    if validation['freeze_sha256'] != spec['base_freeze_sha256']:
        raise ValueError('Wrong historical dataset')
    archive = Path('docs/baselines/p2b-runtime.zip')
    if sha(archive) != spec['runtime_archive_sha256']:
        raise ValueError('Original runtime archive changed')
    with zipfile.ZipFile(archive) as z:
        original = z.read('score_parts/agent.py').decode('utf-8-sig')
    current = Path('src/score_parts/agent.py').read_text(encoding='utf-8-sig')
    def functions(source):
        return {n.name: ast.dump(n) for n in ast.parse(source).body if isinstance(n, ast.FunctionDef)}
    a, b = functions(original), functions(current)
    for name in ('action_schema', 'control_schemas'):
        if a[name] != b[name]:
            raise ValueError('Cannot reconstruct historical schemas with changed function: ' + name)
    frozen = json.loads((dataset / 'freeze.json').read_text(encoding='utf-8'))
    inputs = {}
    def read(path, lines=False):
        inputs[str(path)] = sha(path)
        text = path.read_text(encoding='utf-8')
        return [json.loads(x) for x in text.splitlines() if x.strip()] if lines else json.loads(text)
    tasks = {t['id']: t for t in read(dataset / 'tasks.json')}
    expected = {(t['id'], arm, repeat) for t in tasks.values() if t['split'] == 'evaluation'
                for arm in ('workflow', 'rules', 'agent-none', 'agent-progressive', 'agent-progressive-ack') for repeat in range(3)}
    rows = []
    seen = set()
    for shard in sorted(Path('output/p2b').glob('execution-evaluation-shard*')):
        if not shard.is_dir():
            continue
        for old in read(shard / 'results.jsonl', True):
            key = (old['task_id'], old['arm'], old['repeat'])
            if key in seen:
                raise ValueError('Duplicate original cell')
            seen.add(key)
            folder = shard / f"{old['task_id']}-{old['arm']}-{old['repeat']}"
            plan, receipt, events, transcript = [read(folder / name, name.endswith('jsonl')) for name in
                                                 ('plan.json', 'receipt.json', 'events.jsonl', 'transcript.json')]
            metrics = run_metrics(events, max_pages=plan['max_pages'])
            if metrics['tokens_measured'] != receipt['usage']['tokens_in'] + receipt['usage']['tokens_out']:
                raise ValueError('Historical usage mismatch')
            schemas = frozen['runtime']['tools'] + control_schemas(plan['skills'])
            guard = reconstruct_legacy_guard(plan, receipt, events, transcript, schemas)
            rows.append({**old, **metrics, 'stratum': STRATA[old['difficulty']], 'legacy_guard': guard,
                         'run_dir': str(folder)})
    if seen != expected:
        raise ValueError('Incomplete/extra historical matrix')
    paired = {}
    for arm in ('agent-progressive', 'agent-progressive-ack'):
        groups = {name: {(r['task_id'], r['repeat']): r for r in rows if r['arm'] == name and
                         r['stratum'] == 'feasible_repair' and r['R'] == 7} for name in ('agent-none', arm)}
        keys = groups['agent-none'].keys() & groups[arm].keys()
        paired[arm] = {'pairs': len(keys), 'none_success': sum(groups['agent-none'][k]['success'] for k in keys),
                       'skill_success': sum(groups[arm][k]['success'] for k in keys),
                       'skill_modification_started': sum(groups[arm][k]['modification_started'] for k in keys),
                       'classification': 'Descriptive, post-treatment selected, not causal mediation'}
    for name, expected_hash in inputs.items():
        if sha(Path(name)) != expected_hash:
            raise ValueError('Historical input changed during analysis')
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    report = {'classification': spec['classification'], 'spec_freeze_sha256': sha(SPECS / 'freeze.json'),
              'analysis_script_sha256': sha(Path(__file__)), 'diagnostics_sha256': sha(Path('src/score_parts/diagnostics.py')),
              'base_dataset': validation, 'input_hashes': inputs, 'historical_inputs_unchanged': True,
              'total_runs': len(rows), 'model_runs': sum(r['arm'].startswith('agent-') for r in rows),
              'model_requests': sum(r['R'] or 0 for r in rows),
              'by_arm_stratum': stratified_summary(rows), 'paired_R7': paired, 'rows': rows}
    write_json(output / 'retrospective.json', report)
    print(json.dumps({k: report[k] for k in ('total_runs', 'model_runs', 'model_requests', 'paired_R7')}, indent=2))
    return report


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, default=Path('docs/p2c-evidence/retrospective'))
    analyze(parser.parse_args().output)
