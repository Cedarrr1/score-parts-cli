"""Exact local-payload byte accounting, separate from provider-metered tokens."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
from score_parts.agent_tools import sha, write_json
from score_parts.diagnostics import quantiles


def byte_size(value):
    return len(json.dumps(value, ensure_ascii=False).encode('utf-8'))


def decompose(payload):
    history = payload['history']
    groups = Counter(schema=byte_size(payload['tools']), system=0, task=0, state_card=0,
                     skill_documents=0, earlier_history=0, latest_observation=0)
    observations = [i for i, h in enumerate(history) if 'observation' in h]
    latest = max(observations, default=None)
    for i, item in enumerate(history):
        if 'system' in item:
            system = item['system']
            marker = '\nscore-extract: '
            static_bytes = byte_size(system[system.index(marker):]) - 2 if marker in system else 0
            groups['system'] += byte_size(item) - static_bytes
            groups['skill_documents'] += static_bytes
        elif 'task' in item:
            groups['task'] += byte_size(item)
        elif 'state_card' in item:
            card = item['state_card']
            docs = sum(byte_size(card[k]) for k in ('loaded_skills', 'loaded_references'))
            groups['skill_documents'] += docs
            groups['state_card'] += byte_size(card) - docs
        else:
            group = 'latest_observation' if i == latest else 'earlier_history'
            doc_bytes = 0
            if item.get('action', {}).get('tool') in ('load_skill', 'load_reference'):
                text = item.get('observation', {}).get('text')
                if isinstance(text, str):
                    doc_bytes = byte_size(text)
            groups['skill_documents'] += doc_bytes
            groups[group] += byte_size(item) - doc_bytes
    total = byte_size(history) + len(json.dumps(payload['tools']).encode('utf-8'))
    groups['serialization_structure'] = total - sum(groups.values())
    if groups['serialization_structure'] < 0 or sum(groups.values()) != total:
        raise ValueError('Non-additive byte accounting')
    return {'payload_bytes': total, 'components_bytes': dict(groups)}


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def collect_run(folder, result):
    events = [json.loads(x) for x in (folder / 'events.jsonl').read_text(encoding='utf-8').splitlines()]
    receipt = read_json(folder / 'receipt.json')
    hashes = {str(folder / name): sha(folder / name) for name in ('events.jsonl', 'receipt.json', 'plan.json', 'diagnostic-result.json')}
    records = []
    pending = None
    for event in events:
        kind = event['event_type']
        if kind == 'model_context':
            if pending is not None:
                raise ValueError('Missing usage for previous model context')
            path = folder / event['snapshot']
            if not path.resolve().is_relative_to(folder.resolve()) or sha(path) != event['snapshot_sha256']:
                raise ValueError('Snapshot identity mismatch')
            hashes[str(path)] = sha(path)
            pending = {**decompose(read_json(path)), 'snapshot': str(path),
                       'arm': result['arm'], 'task_id': result['task_id'], 'repeat': result['repeat'],
                       'stratum': result['stratum'], 'request_index': len(records) + 1,
                       'input_estimate': event['input_estimate'], 'action': None}
            if pending['payload_bytes'] != event['payload_bytes']:
                raise ValueError('Payload differs from runtime estimator bytes')
        elif kind == 'model_usage':
            if pending is None:
                raise ValueError('Usage without model context')
            pending['usage'] = {k: event.get(k) for k in ('tokens_in', 'tokens_out', 'cache_read')}
            records.append(pending)
            pending = None
        elif kind == 'decision' and records:
            records[-1]['action'] = event['action']['tool'] + (':dry_run' if event['action'].get('arguments', {}).get('dry_run') else '')
        elif kind == 'model_usage_unavailable':
            raise ValueError('Provider usage unavailable; no complete cost ledger')
    if pending is not None:
        raise ValueError('Unmetered request remains')
    if len(records) != result['R'] or len(records) != receipt['controller_calls']:
        raise ValueError('Request count mismatch')
    for k in ('tokens_in', 'tokens_out', 'cache_read'):
        if sum(r['usage'][k] for r in records) != receipt['usage'][k]:
            raise ValueError('Provider usage totals mismatch: ' + k)
    return records, hashes


def summarize(requests, runs):
    groups = {}
    for arm in sorted({r['arm'] for r in runs}):
        groups[arm] = {}
        for stratum in ('all', 'feasible_repair', 'initially_satisfied', 'bounded_infeasible'):
            rr = [r for r in runs if r['arm'] == arm and (stratum == 'all' or r['stratum'] == stratum)]
            qq = [q for q in requests if q['arm'] == arm and (stratum == 'all' or q['stratum'] == stratum)]
            if not rr:
                continue
            groups[arm][stratum] = {
                'runs': len(rr), 'requests': len(qq), 'successes': sum(r['success'] for r in rr),
                'modification_started_runs': sum(r['modification_started'] for r in rr),
                'request_allocation': dict(Counter(q['action'] or 'no_executed_decision' for q in qq)),
                'stops': dict(Counter(r['stop_reason'] for r in rr)),
                'mean_request_input_tokens': sum(q['usage']['tokens_in'] for q in qq) / len(qq) if qq else None,
                'request_input_tokens': quantiles([q['usage']['tokens_in'] for q in qq]),
                'run_total_tokens': quantiles([r['usage']['tokens_in'] + r['usage']['tokens_out'] for r in rr]),
                'requests_per_run': quantiles([r['R'] for r in rr]),
                'R_first': quantiles([r['R_first'] for r in rr]),
                'T_first': quantiles([r['T_first'] for r in rr]),
                'bytes': {k: {'total': sum(q['components_bytes'][k] for q in qq),
                              **quantiles([q['components_bytes'][k] for q in qq])} for k in requests[0]['components_bytes']},
                'provider_usage': {k: sum(q['usage'][k] for q in qq) for k in ('tokens_in', 'tokens_out', 'cache_read')},
                'wall_ms_total': sum(r['wall_ms'] for r in rr)}
    return groups


def ledger(root, output, *, expected_cells=None, expected_requests=None):
    root, output = Path(root), Path(output)
    reg_path = root / 'registration.json'
    reg = read_json(reg_path)
    runs = [json.loads(x) for x in (root / 'results.jsonl').read_text(encoding='utf-8').splitlines()]
    expected = {(c['task_id'], c['condition']['id'], c['repeat']) for c in reg['schedule']}
    actual = [(r['task_id'], r['arm'], r['repeat']) for r in runs]
    if len(set(actual)) != len(actual) or set(actual) != expected:
        raise ValueError('Cost ledger matrix coverage mismatch')
    requests, hashes = [], {str(reg_path): sha(reg_path), str(root / 'results.jsonl'): sha(root / 'results.jsonl')}
    for result in runs:
        folder = Path(result['run_dir'])
        if not folder.resolve().is_relative_to(root.resolve()):
            raise ValueError('Run escapes experiment')
        records, inputs = collect_run(folder, result)
        requests.extend(records)
        hashes.update(inputs)
    if expected_cells is not None and len(runs) != expected_cells:
        raise ValueError('Unexpected cell count')
    if expected_requests is not None and len(requests) != expected_requests:
        raise ValueError('Unexpected measured request count')
    if not all(sha(Path(p)) == h for p, h in hashes.items()):
        raise ValueError('Ledger inputs changed during analysis')
    report = {'classification': 'Descriptive exact local-estimator payload bytes; provider totals metered separately. No component-level token or invoice attribution.',
              'definitions': {'system': 'System entry excluding static full package suffix, if present',
                              'skill_documents': 'Loaded skill/reference maps in state card plus text values in historical load observations; plus static full-system package suffix (JSON string contents without outer quotes)',
                              'state_card': 'State card excluding the two loaded-document maps',
                              'serialization_structure': 'Remaining wrappers and array punctuation; components sum exactly to estimator payload',
                              'cost': 'Unknown invoice; no byte-proportional token or fee attribution'},
              'script_sha256': sha(Path(__file__)), 'cells': len(runs), 'requests': len(requests),
              'by_arm_stratum': summarize(requests, runs), 'request_rows': requests,
              'input_hashes': hashes, 'inputs_unchanged': True, 'actual_invoice_usd': None}
    if output.exists():
        raise ValueError('Ledger output must be new')
    write_json(output, report)
    print(json.dumps({'cells': len(runs), 'requests': len(requests), 'ledger': str(output)}))
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--root', type=Path, default=Path('output/p2c/mechanism-development'))
    parser.add_argument('--output', type=Path, default=Path('docs/p2d-evidence/p2c-cost-ledger.json'))
    args = parser.parse_args()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    ledger(args.root, args.output)
