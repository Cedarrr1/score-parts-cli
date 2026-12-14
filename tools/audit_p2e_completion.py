"""Supplementary completion audit; no edits to registered scripts or model reruns.
Independent Decimal calculations verify monetary reservations and all returned decisions.
"""
from collections import Counter, defaultdict
from decimal import Decimal, ROUND_FLOOR
import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import zipfile

from score_parts.agent_tools import sha, write_json
from score_parts.dataset import validate_dataset


def audit_budget_trace(plan, receipt, events):
    policy = plan['budget_policy']
    rates = {k: Decimal(str(v)) for k, v in policy['prices'].items()}
    cap = Decimal(str(policy['cost_limit_usd']))
    tokens = requests = 0
    cost = Decimal(0)
    pending_output = None
    cost_checks = 0
    max_output = 0
    for event in events:
        kind = event['event_type']
        if kind == 'model_context':
            if pending_output is not None:
                raise ValueError('Model context without resolving previous request')
            estimate = event['input_estimate']
            raw_remaining = plan['limits']['tokens'] - tokens
            if estimate + 256 > raw_remaining:
                raise ValueError('Request would violate raw-token reservation')
            pending_output = min(1024, max(256, raw_remaining - estimate))
            if policy['mode'] == 'economic':
                reserve = (Decimal(estimate) * rates['input'] + 256 * rates['output']) / 1000000
                if reserve > cap - cost:
                    raise ValueError('Request would violate monetary reservation')
                affordable = int(((cap-cost-Decimal(estimate)*rates['input']/1000000) * 1000000 / rates['output']).to_integral_value(rounding=ROUND_FLOOR))
                pending_output = min(pending_output, affordable)
                if pending_output < 256:
                    raise ValueError('Request output reservation below minimum')
                cost_checks += 1
        elif kind == 'model_usage':
            if pending_output is None:
                raise ValueError('Unreserved model usage')
            i, o, h = (event[k] for k in ('tokens_in', 'tokens_out', 'cache_read'))
            if any(type(v) is not int or v < 0 for v in (i, o, h)) or h > i:
                raise ValueError('Invalid measured usage')
            if o > pending_output:
                raise ValueError('Observed output exceeds reconstructed registered max_output')
            max_output = max(max_output, o)
            cost += (Decimal(i-h)*rates['input'] + Decimal(h)*rates['cached'] + Decimal(o)*rates['output']) / 1000000
            tokens += i + o
            requests += 1
            if not math.isclose(float(cost), event['cost_usd'], rel_tol=0, abs_tol=1e-12):
                raise ValueError('Event cost differs from independent Decimal calculation')
            pending_output = None
        elif kind in ('decision', 'tool_result'):
            if tokens > plan['limits']['tokens']:
                raise ValueError('Decision or tool executed after raw overrun')
            if policy['mode'] == 'economic' and cost > cap:
                raise ValueError('Decision or tool executed after monetary overrun')
            if kind == 'decision':
                if event['action']['tool'] in ('load_skill', 'load_reference'):
                    raise ValueError('Corrected full/none executor proposed hidden loader')
        elif kind == 'budget_guard':
            cause = event['cause']
            if cause == 'cost_request_estimate':
                expected = (Decimal(event['input_estimate'])*rates['input'] + 256*rates['output']) / 1000000
                if expected <= cap-cost:
                    raise ValueError('Monetary guard incorrectly rejected affordable estimate')
                if not math.isclose(float(expected), event['request_cost_upper_usd'], rel_tol=0, abs_tol=1e-12):
                    raise ValueError('Monetary guard upper cost mismatch')
            elif cause == 'next_request_estimate':
                if event['input_estimate'] + event['output_reserve'] <= plan['limits']['tokens']-tokens:
                    raise ValueError('Token guard incorrectly rejected affordable estimate')
    if pending_output is not None:
        raise ValueError('Unresolved model request')
    if requests != receipt['controller_calls']:
        raise ValueError('Receipt request count mismatch')
    if not math.isclose(float(cost), receipt['cost_usd'], rel_tol=0, abs_tol=1e-12):
        raise ValueError('Receipt cost mismatch')
    if tokens > plan['limits']['tokens'] or tokens > policy['raw_safety_tokens']:
        raise ValueError('Actual raw overrun in completed matrix')
    if policy['mode'] == 'economic' and cost > cap:
        raise ValueError('Actual monetary overrun in completed matrix')
    return {'pass': True, 'requests': requests, 'monetary_reservation_checks': cost_checks,
            'cost_usd': float(cost), 'measured_tokens': tokens, 'max_measured_output': max_output,
            'reservation_provenance': 'Input estimates are logged; max_output bound reconstructed from frozen source, not wire-captured'}


def audit(output):
    from run_p2e import validate_registration
    regpath = Path('output/p2e/budget-development/registration.json')
    reg, tasks = validate_registration(regpath)
    root = Path(reg['output'])
    analysis_path = Path('docs/p2e-evidence/mechanism-analysis.json')
    report = json.loads(analysis_path.read_text(encoding='utf-8'))
    ledger_path = root / 'cost-ledger.json'
    ledger = json.loads(ledger_path.read_text(encoding='utf-8'))
    assert sha(ledger_path) == report['cost_ledger_sha256']
    assert report['matrix_cells'] == 144 and report['model_requests'] == 725
    assert report['all_engineering_audits_pass']
    assert len(report['input_state_audits']) == 144 and sum(a['contexts'] for a in report['input_state_audits']) == 725
    manifests = [report, ledger,
                 json.loads(Path('docs/p2d-evidence/p2c-cost-ledger-final.json').read_text(encoding='utf-8')),
                 json.loads(Path('docs/p2d-evidence/mechanism-analysis.json').read_text(encoding='utf-8')),
                 json.loads(Path('docs/p2c-evidence/mechanism-analysis.json').read_text(encoding='utf-8')),
                 json.loads(Path('docs/p2c-evidence/retrospective/retrospective.json').read_text(encoding='utf-8'))]
    hashes = {}
    for manifest in manifests:
        for name, expected in manifest['input_hashes'].items():
            if name in hashes and hashes[name] != expected:
                raise ValueError('Historical hash manifests disagree')
            hashes[name] = expected
    for name, expected in hashes.items():
        if sha(Path(name)) != expected:
            raise ValueError('Original evidence changed: '+name)
    rows = [json.loads(x) for x in (root / 'results.jsonl').read_text(encoding='utf-8').splitlines()]
    audits = []
    sensitivity = []
    tools_by_skill = defaultdict(set)
    decimal_costs = defaultdict(Decimal)
    for row in rows:
        folder = Path(row['run_dir'])
        plan = json.loads((folder / 'plan.json').read_text(encoding='utf-8'))
        receipt = json.loads((folder / 'receipt.json').read_text(encoding='utf-8'))
        events = [json.loads(x) for x in (folder / 'events.jsonl').read_text(encoding='utf-8').splitlines()]
        result = audit_budget_trace(plan, receipt, events)
        audits.append({'task_id': row['task_id'], 'arm': row['arm'], 'repeat': row['repeat'], **result})
        if receipt['reviewed'] or receipt['packaged']:
            raise ValueError('Unexpected delivery flags')
        cumulative = Decimal(0)
        values = []
        prices = {k: Decimal(str(v)) for k, v in plan['budget_policy']['prices'].items()}
        for event in events:
            if event['event_type'] == 'model_context':
                snapshot = folder / event['snapshot']
                if sha(snapshot) != event['snapshot_sha256']:
                    raise ValueError('Snapshot changed after original audit')
                payload = json.loads(snapshot.read_text(encoding='utf-8'))
                names = tuple(t['name'] for t in payload['tools'])
                if len(names) != 8 or 'load_skill' in names or 'load_reference' in names:
                    raise ValueError('Unexpected corrected executor tools')
                tools_by_skill[row['skill_mode']].add(names)
            elif event['event_type'] == 'model_usage':
                cumulative += (Decimal(event['tokens_in']-event['cache_read'])*prices['input'] + Decimal(event['cache_read'])*prices['cached'] + Decimal(event['tokens_out'])*prices['output'])/1000000
                values.append(cumulative)
        decimal_costs[row['arm']] += cumulative
        sensitivity.append({'task_id':row['task_id'],'arm':row['arm'],'repeat':row['repeat'],
                            'observed_requests':len(values),'observed_prefix_policy_usd':float(cumulative),
                            'caps':[{'cap_usd':float(cap), 'first_observed_usage_exceeding_cap':next((i+1 for i,v in enumerate(values) if v>cap),None)}
                                    for cap in (Decimal('.0024'),Decimal('.0048'),Decimal('.0096'))]})
    assert tools_by_skill['none'] == tools_by_skill['full'] and len(tools_by_skill['full']) == 1
    assert all(sum(q['components_bytes'].values()) == q['payload_bytes'] for q in ledger['request_rows'])
    for arm, value in decimal_costs.items():
        assert math.isclose(float(value), report['economic_policy_costs'][arm], rel_tol=0, abs_tol=1e-12)
    baseline = Path('docs/baselines/p2d-runtime.json')
    archive = json.loads(baseline.read_text(encoding='utf-8'))
    assert sha(baseline.with_suffix('.zip')) == archive['archive_sha256']
    with zipfile.ZipFile(baseline.with_suffix('.zip')) as z:
        assert all(hashlib.sha256(z.read('score_parts/'+p)).hexdigest() == h for p,h in archive['runtime']['files'].items())
    tests = json.loads(Path('docs/p2e-evidence/tests.json').read_text(encoding='utf-8'))
    assert tests['tests'] == 90 and tests['exit']['exit_code'] == 0
    assert sha(Path('output/p2e/tests.log')) == tests['log_sha256']
    assert json.loads(Path('output/p2e/experiment-exit.json').read_text(encoding='utf-8'))['exit_code'] == 0
    assert validate_dataset(reg['spec']['base_dataset'], check_runtime=False)['valid']
    assert not list(root.rglob('*.zip'))
    replay = json.loads(Path('docs/p2e-evidence/interface-replay.json').read_text(encoding='utf-8'))
    assert not replay['results'][0]['artifact_oracle'] and replay['results'][1]['artifact_oracle']
    if output.exists():
        raise ValueError('Completion audit output must be new')
    result = {'classification':'Post-execution independent completion/monetary audit, not a protocol amendment',
              'date':'2026-11-25','complete':True,'registration_sha256':sha(regpath),
              'analysis_sha256':sha(analysis_path),'script_sha256':sha(Path(__file__)),
              'checks':{'frozen_runtime_specs_scripts_match':True,'all_144_cells_and_725_inputs_audited':True,
                        'input_artifact_and_oracle_checks_pass':True,'prices_and_usd_recomputed_independently':True,
                        'every_request_reservation_and_output_bound_checked':True,'no_decision_after_overrun':True,
                        'corrected_8_schemas_same_across_skills':True,'hidden_loaders_absent':True,
                        'new_and_historical_inputs_unchanged':True,'original_p2d_runtime_archive_verified':True,
                        'cost_ledger_additive':True,'original_90_tests_pass':True,'observed_experiment_exit_zero':True,
                        'engineering_replay_verified':True,'no_reviewed_packaged_or_zip':True},
              'historical_and_new_input_files_verified':len(hashes),'budget_audits':audits,
              'observed_prefix_sensitivity':sensitivity,
              'sensitivity_note':'Only observed requests revalued; lower thresholds cannot identify new terminal actions or success and larger thresholds do not predict continuation.',
              'policy_usd_by_condition':{k:float(v) for k,v in decimal_costs.items()}}
    write_json(output, result)
    print(json.dumps({'complete':True,'runs':len(audits),'requests':sum(a['requests'] for a in audits),'verified_input_files':len(hashes)}))
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--output',type=Path,default=Path('docs/p2e-evidence/completion-audit.json'))
    audit(parser.parse_args().output)
