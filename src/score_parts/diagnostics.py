"""Descriptive diagnostics shared by retrospective and prospective mechanism studies."""
import json
import math
from collections import Counter

STRATA = {'page_reduction': 'feasible_repair', 'geometric_recovery': 'feasible_repair',
          'already_satisfied': 'initially_satisfied', 'bounded_infeasible': 'bounded_infeasible'}


def quantiles(values):
    observed = sorted(x for x in values if x is not None)
    def q(p):
        if not observed:
            return None
        x = (len(observed) - 1) * p
        lower, upper = math.floor(x), math.ceil(x)
        return observed[lower] + (observed[upper] - observed[lower]) * (x - lower)
    return {'n_observed': len(observed), 'n_missing': len(values) - len(observed),
            'p25': q(.25), 'p50': q(.5), 'p75': q(.75)}


def run_metrics(events, *, max_pages):
    requests = 0
    tokens = 0
    first_tokens = first_request = None
    modified = set()
    evidence = set()
    satisfied = {'score-extract': False, 'layout-repair': False}
    loads_after = 0
    unclassified_loads = 0
    repeated_evidence = 0
    allocation = Counter()
    previous_candidates = set()
    usage_missing = any(e['event_type'] == 'model_usage_unavailable' for e in events)
    for e in events:
        kind = e['event_type']
        if kind == 'model_usage':
            requests += 1
            tokens += e['tokens_in'] + e['tokens_out']
        if kind == 'decision':
            action = e['action']
            name, args = action['tool'], action.get('arguments', {})
            allocation[name + (':dry_run' if args.get('dry_run') else '')] += 1
            if name in {'load_skill', 'load_reference'}:
                if args.get('name') not in satisfied:
                    unclassified_loads += 1
                elif satisfied[args['name']]:
                    loads_after += 1
        if kind != 'tool_result' or not e['tool_ok']:
            continue
        name, args = e['tool_name'], e['arguments']
        artifacts = e['result'].get('artifacts', [])
        if name == 'extract_part' and not args.get('dry_run') and artifacts:
            satisfied['score-extract'] = True
        if name == 'apply_layout_patch' and not args.get('dry_run'):
            fresh = [r for r in artifacts if r['id'] not in previous_candidates]
            if fresh:
                modified.update(r['id'] for r in fresh)
                if first_tokens is None:
                    first_tokens = None if usage_missing else tokens
                    first_request = None if usage_missing else requests
        for r in artifacts:
            previous_candidates.add(r['id'])
            report = r.get('verification')
            if not report:
                continue
            key = json.dumps({'hashes': r['hashes'], 'layout': r['layout'], 'max_pages': max_pages}, sort_keys=True)
            if name in {'verify_part', 'inspect_layout'} and key in evidence:
                repeated_evidence += 1
            evidence.add(key)
            if name in {'render_part', 'apply_layout_patch'} and not args.get('dry_run'):
                satisfied['layout-repair'] = (report['hard_pass'] and
                    not any(x['code'] != 'page_turn_review' for x in report['findings']))
    guards = [e for e in events if e['event_type'] == 'budget_guard']
    return {'R': None if usage_missing else requests, 'T_first': first_tokens, 'R_first': first_request,
            'effective_modifications': len(modified), 'modification_started': bool(modified),
            'stopped_before_modification': not modified, 'tokens_measured': tokens,
            'repeat_evidence_calls': repeated_evidence, 'load_calls_after_satisfied': loads_after,
            'unclassified_qa_load_calls': unclassified_loads, 'request_allocation': dict(allocation),
            'budget_guard_direct': guards[-1]['cause'] if guards else None}


def reconstruct_legacy_guard(plan, receipt, events, transcript, schemas):
    """Replay only byte/usage accounting, never infer an unobserved model action."""
    if receipt['stop_reason'] != 'token_limit':
        return {'classification': 'not_token_limit', 'provenance': 'reconstructed'}
    cumulative = 0
    previous_input = previous_bytes = None
    position = 2
    for index, e in enumerate(events):
        if e['event_type'] != 'model_usage':
            continue
        payload_bytes = (len(json.dumps(transcript[:position], ensure_ascii=False).encode()) +
                         len(json.dumps(schemas).encode()))
        previous_bytes, previous_input = payload_bytes, e['tokens_in']
        cumulative += e['tokens_in'] + e['tokens_out']
        following = []
        for next_e in events[index + 1:]:
            if next_e['event_type'] == 'model_usage':
                break
            following.append(next_e)
        decisions = [x['action'] for x in following if x['event_type'] == 'decision']
        if decisions and position < len(transcript) and transcript[position].get('action') == decisions[0]:
            position += 1
    remaining = plan['limits']['tokens'] - cumulative
    detail = {'provenance': 'reconstructed', 'remaining_tokens': remaining,
              'history_observations_consumed': position - 2}
    if remaining < 0:
        return {**detail, 'classification': 'observed_overrun'}
    if remaining < 512:
        return {**detail, 'classification': 'remaining_floor'}
    payload_bytes = (len(json.dumps(transcript[:position], ensure_ascii=False).encode()) +
                     len(json.dumps(schemas).encode()))
    estimate = (payload_bytes + 512 if previous_input is None else
                previous_input + max(0, payload_bytes - previous_bytes) + 512)
    label = ('reconstructed_next_request_estimate' if estimate + 256 > remaining and position == len(transcript)
             else 'unknown')
    return {**detail, 'classification': label, 'input_estimate': estimate, 'payload_bytes': payload_bytes}


def stratified_summary(rows):
    result = {}
    for arm in sorted({r['arm'] for r in rows}):
        result[arm] = {}
        for stratum in ('all', 'feasible_repair', 'initially_satisfied', 'bounded_infeasible'):
            group = [r for r in rows if r['arm'] == arm and (stratum == 'all' or r['stratum'] == stratum)]
            if not group:
                continue
            n = len(group)
            result[arm][stratum] = {
                'runs': n, 'successes': sum(r['success'] for r in group),
                'success_rate': sum(r['success'] for r in group) / n,
                'modification_started_runs': sum(r['modification_started'] for r in group),
                'modification_started_rate': sum(r['modification_started'] for r in group) / n,
                'no_modification_runs': sum(not r['modification_started'] for r in group),
                'stops_without_modification': dict(Counter(r['stop_reason'] for r in group if not r['modification_started'])),
                'R': quantiles([r['R'] for r in group]),
                'T_first': quantiles([r['T_first'] for r in group]),
                'R_first': quantiles([r['R_first'] for r in group]),
                'T_first_fraction': quantiles([r['T_first'] / 16000 if r['T_first'] is not None else None for r in group]),
                'repeat_evidence_calls': quantiles([r['repeat_evidence_calls'] for r in group]),
                'load_calls_after_satisfied': quantiles([r['load_calls_after_satisfied'] for r in group]),
                'budget_guards': dict(Counter(r.get('budget_guard_direct') or r.get('legacy_guard', {}).get('classification', 'none') for r in group)),
                'request_allocation': dict(sum((Counter(r['request_allocation']) for r in group), Counter()))}
    return result
