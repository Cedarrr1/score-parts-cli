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


def audit_model_inputs(folder, plan, receipt, events, transcript, source_summary):
    candidates = {}
    loaded, references = set(), set()
    seen = set()
    domain = calls = tokens = 0
    no_progress = 0
    last_score = None
    position = 2
    previous_bytes = previous_input = None
    contexts = 0
    for e in events:
        kind = e['event_type']
        if kind == 'model_context':
            contexts += 1
            snapshot = folder / e['snapshot']
            if not snapshot.resolve().is_relative_to(folder.resolve()) or sha(snapshot) != e['snapshot_sha256']:
                raise ValueError('Model input snapshot path/hash mismatch')
            payload = json.loads(snapshot.read_text(encoding='utf-8'))
            history = payload['history']
            cards = [h['state_card'] for h in history if 'state_card' in h]
            if len(cards) != 1 or set(cards[0]) != set(FIELDS):
                raise ValueError('Model input state schema mismatch')
            card = cards[0]
            if digest(card) != e['state_sha256']:
                raise ValueError('Model state hash mismatch')
            expected_candidates = [{k: compact(r[k]) for k in ('id', 'parent', 'layout', 'hashes', 'verification')}
                                   for r in candidates.values()]
            eligible = [r for r in candidates.values() if score_candidate(r) is not None]
            best = min(eligible, key=score_candidate)['id'] if eligible else None
            expected = {
                'task': {**transcript[1]['task'], 'source_sha256': plan['source_sha256']},
                'source_summary': source_summary,
                'candidates': expected_candidates, 'best_candidate_id': best,
                'loaded_skills': {n: skill_library.body(n) for n in sorted(loaded)},
                'loaded_references': {n: skill_library.reference(n) for n in sorted(references)},
                'resources': {'remaining_controller_requests': plan['limits']['controller_steps'] - calls,
                              'remaining_domain_calls': plan['limits']['domain_calls'] - domain,
                              'remaining_modifications': 3 - max(0, len(candidates) - 1),
                              'remaining_tokens': plan['limits']['tokens'] - tokens},
                'guards': {'no_progress': no_progress, 'load_policy': plan['load_policy'], 'load_acknowledgments': []},
                'action_memory': [{'action': json.loads(sig), 'candidate_state_sha256': state,
                                   'loaded_skills': list(names), 'loaded_references': list(refs)}
                                  for sig, state, names, refs in sorted(seen)]}
            for key, value in expected.items():
                if card[key] != value:
                    raise ValueError('Independent state mismatch: ' + key)
            successful_attempts = {(r['hashes']['xml'], r['layout']['scale'], r['layout']['margin_mm'])
                                   for r in candidates.values() if r['layout']}
            actual_attempts = {(r['content_sha256'], r['scale'], r['margin_mm']) for r in card['attempted_layouts']}
            if actual_attempts != successful_attempts:
                raise ValueError('Attempted layouts differ from observed renders; inspect any failed render separately')
            if history != model_history(transcript[:position], card, plan['context_mode']):
                raise ValueError('Context retention policy mismatch')
            if payload['tools'] != tool_schemas() + control_schemas(plan['skills']):
                raise ValueError('Model tools changed')
            size = len(json.dumps(history, ensure_ascii=False).encode()) + len(json.dumps(payload['tools']).encode())
            estimate = input_estimate(size, previous_input, previous_bytes)
            if size != e['payload_bytes'] or estimate != e['input_estimate']:
                raise ValueError('Input estimate mismatch')
            previous_bytes = size
        elif kind == 'model_usage':
            calls += 1
            previous_input = e['tokens_in']
            tokens += e['tokens_in'] + e['tokens_out']
        elif kind == 'decision':
            action = e['action']
            if action['tool'] not in {'finish', 'escalate'}:
                state = json.dumps([(r['id'], r['layout'], r['verification']) for r in candidates.values()], sort_keys=True)
                seen.add((json.dumps(action, sort_keys=True), hashlib.sha256(state.encode()).hexdigest(),
                          tuple(sorted(loaded)), tuple(sorted(references))))
                if position < len(transcript) and transcript[position]['action'] == action:
                    position += 1
        elif kind == 'skill_loaded':
            loaded.add(e['skill_name'])
        elif kind == 'reference_loaded':
            references.add(e['skill_name'])
        elif kind == 'tool_result':
            if tokens > plan['limits']['tokens']:
                raise ValueError('Tool executed after token overrun')
            domain += 1
            for r in e['result'].get('artifacts', []):
                candidates[r['id']] = copy.deepcopy(r)
            eligible = [r for r in candidates.values() if score_candidate(r) is not None]
            current = min((score_candidate(r)[:3] for r in eligible), default=None)
            if e['tool_name'] == 'apply_layout_patch' and e['tool_ok'] and not e['arguments'].get('dry_run'):
                no_progress = no_progress + 1 if last_score is not None and (current is None or current >= last_score) else 0
            last_score = current
    if contexts != receipt['controller_calls'] or calls != receipt['controller_calls']:
        raise ValueError('Model context/usage call count mismatch')
    if domain != receipt['domain_calls'] or tokens != receipt['usage']['tokens_in'] + receipt['usage']['tokens_out']:
        raise ValueError('Usage/domain accounting mismatch')
    if domain > 12 or calls > 21 or max(0, len(candidates) - 1) > 3:
        raise ValueError('Run limit exceeded')
    return {'contexts': contexts, 'usage_events': calls, 'domain_calls': domain, 'pass': True}


def contrasts(rows):
    rng = random.Random(20261125)
    values = []
    for metric in ('modification_started', 'success'):
        units = defaultdict(dict)
        for r in rows:
            if r['stratum'] == 'feasible_repair':
                units[(r['family'], r['task_id'], r['repeat'])][r['arm']] = float(r[metric])
        by_family = defaultdict(list)
        for (family, _, _), v in units.items():
            none = v['projection_state-none'] - v['history_state-none']
            progressive = v['projection_state-progressive'] - v['history_state-progressive']
            by_family[family].append((none, progressive, progressive - none))
        families = sorted(by_family)
        for index, label in enumerate(('none_projection_minus_history', 'progressive_projection_minus_history', 'interaction')):
            pooled = [x[index] for v in by_family.values() for x in v]
            bootstrap = []
            for _ in range(10000):
                sample = [x[index] for f in rng.choices(families, k=len(families)) for x in by_family[f]]
                bootstrap.append(sum(sample) / len(sample))
            bootstrap.sort()
            values.append({'metric': metric, 'contrast': label, 'delta': sum(pooled) / len(pooled),
                           'family_clusters': len(families), 'ci95_exploratory': [bootstrap[250], bootstrap[9750]],
                           'note': 'Development data, few clusters; no confirmatory or noninferiority claim'})
    return values


def summarize_experiment(registration):
    from run_p2c import validate_registration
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
                         'description_variant': 'D2', 'load_policy': 'strict', 'limits': reg['spec']['limits'],
                         'model_configuration': reg['spec']['model_configuration'],
                         'projection_spec_sha256': reg['projection_spec_sha256'],
                         'input_estimator': 'observed-usage-current-utf8-upper-v2'}
        for key, value in expected_plan.items():
            if plan[key] != value:
                raise ValueError('Run plan differs from registration: ' + key)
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
              'interpretation': 'Exploratory development; concurrent controls only. No causal mediation, holdout generalization, noninferiority, or skill-benefit claim from modification initiation alone.'}
    write_json(root / 'analysis.json', report)
    target = Path('docs/p2c-evidence')
    target.mkdir(parents=True, exist_ok=True)
    write_json(target / 'mechanism-analysis.json', report)
    print(json.dumps({'cells': len(rows), 'model_requests': report['model_requests'], 'audits_pass': report['all_engineering_audits_pass']}, indent=2))
    return report


def digest_system(transcript):
    return hashlib.sha256(transcript[0]['system'].encode()).hexdigest()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--registration', type=Path, default=Path('output/p2c/mechanism-development/registration.json'))
    summarize_experiment(parser.parse_args().registration)
