"""Independent coverage, input-state, budget and artifact audit for registered P2c runs."""
import argparse
from collections import Counter, defaultdict
import copy
import hashlib
import json
from pathlib import Path
import random
from score_parts import skill_library
from score_parts.agent import compact, control_schemas, score_candidate
from score_parts.agent_tools import sha, write_json, tool_schemas
from score_parts.benchmark import oracle
from score_parts.context_projection import FIELDS, digest, input_estimate, model_history
from score_parts.diagnostics import run_metrics, stratified_summary
from score_parts.verifier import verify_part


from audit_p2e import audit_model_inputs


def contrasts(rows):
    rng = random.Random(20261125)
    result = []
    for metric in ('modification_started', 'success'):
        for stratum in ('feasible_repair', 'initially_satisfied', 'bounded_infeasible'):
            units = defaultdict(dict)
            for row in rows:
                if row['stratum'] == stratum:
                    units[(row['family'], row['task_id'], row['repeat'])][(row['skill_mode'], row['budget_mode'])] = float(row[metric])
            clusters = defaultdict(list)
            for (family, _, _), v in units.items():
                none = v[('none', 'economic')] - v[('none', 'tokens')]
                full = v[('full', 'economic')] - v[('full', 'tokens')]
                clusters[family].append((none, full, full-none,
                                        v[('full','tokens')]-v[('none','tokens')],
                                        v[('full','economic')]-v[('none','economic')]))
            families = sorted(clusters)
            for index, name in enumerate(('none_economic_minus_tokens','full_economic_minus_tokens','interaction',
                                          'tokens_full_minus_none','economic_full_minus_none')):
                pooled = [v[index] for group in clusters.values() for v in group]
                samples = []
                for _ in range(10000):
                    sample = [v[index] for f in rng.choices(families, k=len(families)) for v in clusters[f]]
                    samples.append(sum(sample)/len(sample))
                samples.sort()
                result.append({'metric':metric,'stratum':stratum,'contrast':name,'delta':sum(pooled)/len(pooled),
                               'family_clusters':len(families),'ci95_exploratory':[samples[250],samples[9750]],
                               'note':'Previously inspected development tasks; not a skill-value, noninferiority, or broad causal claim'})
    return result


def summarize_experiment(registration):
    from run_p2e import validate_registration
    reg, tasks = validate_registration(registration)
    root = Path(reg['output'])
    terminal = json.loads((root / 'terminal.json').read_text(encoding='utf-8'))
    if terminal['failures'] or terminal['completed'] != reg['spec']['cells']:
        raise ValueError('Execution incomplete; failed cells must be retained and explained')
    rows = [json.loads(x) for x in (root / 'results.jsonl').read_text(encoding='utf-8').splitlines()]
    expected = {(c['task_id'], c['condition']['id'], c['repeat']) for c in reg['schedule']}
    actual = [(r['task_id'], r['arm'], r['repeat']) for r in rows]
    if len(actual) != len(set(actual)) or set(actual) != expected:
        raise ValueError('Incomplete/duplicate/extra mechanism matrix')
    by_id = {t['id']: t for t in tasks}
    from score_parts.engine import inspect_score
    audits = []
    evidence = {str(registration): sha(registration), str(root / 'results.jsonl'): sha(root / 'results.jsonl')}
    for row in rows:
        condition = next(c['condition'] for c in reg['schedule'] if (c['task_id'],c['condition']['id'],c['repeat'])==(row['task_id'],row['arm'],row['repeat']))
        if any(row[k] != condition[k] for k in ('context_mode','skill_mode','budget_mode')):
            raise ValueError('Condition labels differ from registration')
        task = by_id[row['task_id']]
        folder = Path(row['run_dir'])
        if not folder.resolve().is_relative_to(root.resolve()):
            raise ValueError('Run path escapes experiment')
        values = []
        for name in ('plan.json', 'receipt.json', 'events.jsonl', 'transcript.json'):
            path = folder / name
            evidence[str(path)] = sha(path)
            text = path.read_text(encoding='utf-8')
            values.append([json.loads(x) for x in text.splitlines()] if name.endswith('jsonl') else json.loads(text))
        plan, receipt, events, transcript = values
        expected_plan = {'context_mode': row['context_mode'], 'skills': row['skill_mode'],
                         'task_id': task['id'], 'repeat': row['repeat'], 'controller': 'agent',
                         'source_sha256': task['source_sha256'], 'part_id': task['part_id'],
                         'max_pages': task['max_pages'], 'initial_layout': task['initial_layout'],
                         'description_variant': 'D2', 'load_policy': 'strict', 'limits': {**reg['spec']['limits'], 'tokens':reg['spec']['token_caps'][row['budget_mode']]},
                         'tool_visibility':'preloaded', 'budget_policy': {'mode':row['budget_mode'], 'cost_limit_usd':reg['spec']['cost_limit_usd'], 'prices':reg['spec']['prices'], 'raw_safety_tokens':reg['spec']['raw_safety_tokens']},
                         'model_configuration': reg['spec']['model_configuration'],
                         'projection_spec_sha256': reg['projection_spec_sha256'],
                         'input_estimator': 'observed-usage-current-utf8-upper-v2'}
        for key, value in expected_plan.items():
            if plan[key] != value:
                raise ValueError('Run plan differs from registration: ' + key)
        if not receipt['usage_complete'] or receipt['cost_usd'] is None:
            raise ValueError('Incomplete metering prevents economic analysis')
        if sha(folder / 'receipt.json') != row['receipt_sha256'] or row['registration_sha256'] != sha(registration):
            raise ValueError('Run result receipt/registration hash mismatch')
        if digest_system(transcript) != plan['system_sha256']:
            raise ValueError('System prompt changed')
        source = Path(reg['spec']['base_dataset']) / task['source']
        if sha(source) != task['source_sha256'] or receipt['reviewed'] or receipt['packaged']:
            raise ValueError('Source or delivery invariant failed')
        audit = audit_model_inputs(folder, plan, receipt, events, transcript, inspect_score(source))
        for k, value in run_metrics(events, max_pages=task['max_pages']).items():
            if row[k] != value:
                raise ValueError('Diagnostic metric mismatch: ' + k)
        if oracle(task, Path(reg['spec']['base_dataset']), receipt, folder) != row['success']:
            raise ValueError('Independent artifact oracle disagrees')
        if receipt['selected_candidate']:
            xml = folder / receipt['artifacts']['xml']['path']
            pdf = folder / receipt['artifacts']['pdf']['path']
            fresh = verify_part(source, xml, task['part_id'], pdf, max_pages=task['max_pages'])
            if fresh != receipt['verification']:
                raise ValueError('Fresh verification differs')
        audits.append(audit)
    stats = stratified_summary(rows)
    for arm, strata in stats.items():
        for stratum, summary in strata.items():
            group = [r for r in rows if r['arm'] == arm and (stratum == 'all' or r['stratum'] == stratum)]
            by_task = defaultdict(list)
            for r in group:
                by_task[r['task_id']].append(r['success'])
            summary['task_all_three_success_rate'] = sum(all(v) for v in by_task.values()) / len(by_task)
            summary['usage_totals'] = {k: sum(r['usage'][k] or 0 for r in group) for k in ('tokens_in', 'tokens_out', 'cache_read')}
            summary['wall_ms_total'] = sum(r['wall_ms'] for r in group)
    report = {'classification': reg['classification'], 'registration_sha256': sha(registration),
              'spec_freeze_sha256': reg['spec_freeze_sha256'], 'runtime': reg['runtime'],
              'scripts': reg['scripts'], 'matrix_cells': len(rows),
              'model_requests': sum(r['R'] for r in rows), 'input_state_audits': audits,
              'all_engineering_audits_pass': all(a['pass'] for a in audits),
              'by_condition_stratum': stats, 'paired_contrasts': contrasts(rows),
              'input_hashes': evidence, 'actual_invoice_cost': None,
              'interpretation': 'Exploratory development; concurrent controls only. No causal mediation, holdout generalization, noninferiority, or skill-benefit claim; delivery timing, available knowledge and loading steps differ.'}
    from cost_ledger import ledger
    cost = ledger(root, root / 'cost-ledger.json', expected_cells=144)
    report['cost_ledger_sha256'] = sha(root / 'cost-ledger.json')
    report['cost_summary'] = cost['by_arm_stratum']
    report['default_policy_changed'] = False
    report['adoption_rule'] = 'Exploratory budget-policy factorial only. No production adoption or skill-line termination; use paired outcomes and cost/success frontiers to choose next isolated research question. Fresh balanced holdout required.'
    report['termination_details'] = {arm: dict(Counter(r['termination_detail'] for r in rows if r['arm']==arm)) for arm in stats}
    report['economic_policy_costs'] = {arm:sum(r['cost_usd'] for r in rows if r['arm']==arm) for arm in stats}
    write_json(root / 'analysis.json', report)
    target = Path('docs/p2e-evidence')
    target.mkdir(parents=True, exist_ok=True)
    write_json(target / 'mechanism-analysis.json', report)
    print(json.dumps({'cells': len(rows), 'model_requests': report['model_requests'], 'audits_pass': report['all_engineering_audits_pass']}, indent=2))
    return report


def digest_system(transcript):
    return hashlib.sha256(transcript[0]['system'].encode()).hexdigest()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--registration', type=Path, default=Path('output/p2e/budget-development/registration.json'))
    summarize_experiment(parser.parse_args().registration)
