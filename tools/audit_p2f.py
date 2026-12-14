"""Independent observed-state audit across archived bridge and finish/placement conditions."""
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
from score_parts import budget_policy as budgets
import math


def audit_model_inputs(folder, plan, receipt, events, transcript, source_summary):
    candidates = {}
    loaded = set(skill_library.NAMES) if plan['skills'] == 'full' else set()
    references = set(loaded)
    seen = set()
    domain = calls = tokens = 0
    no_progress = 0
    last_score = None
    position = 2
    previous_bytes = previous_input = None
    contexts = 0
    cost = 0.0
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
            policy = plan.get('budget_policy')
            if policy and policy['cost_limit_usd'] is not None:
                expected['resources']['cost_budget'] = budgets.visible_budget(policy['mode'], cost, policy['cost_limit_usd'])
            if plan.get('knowledge_placement') == 'system_only':
                expected['loaded_skills'] = {n:{'location':'system'} for n in sorted(loaded)}
                expected['loaded_references'] = {n:{'location':'system'} for n in sorted(references)}
                for n in sorted(loaded):
                    if skill_library.body(n) not in history[0]['system'] or skill_library.reference(n) not in history[0]['system']:
                        raise ValueError('System-only representation lost frozen knowledge')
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
            if payload['tools'] != tool_schemas() + control_schemas(plan['skills'], plan.get('tool_visibility','legacy')):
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
            if plan.get('budget_policy',{}).get('prices'):
                cost += budgets.usage_cost(e, plan['budget_policy']['prices'])
                if not math.isclose(cost, e['cost_usd'], rel_tol=0, abs_tol=1e-12):
                    raise ValueError('Monetary usage accounting mismatch')
        elif kind == 'decision':
            action = e['action']
            if action['tool'] not in {'finish', 'escalate'}:
                state = json.dumps([(r['id'], r['layout'], r['verification']) for r in candidates.values()], sort_keys=True)
                seen.add((json.dumps(action, sort_keys=True), hashlib.sha256(state.encode()).hexdigest(),
                          tuple(sorted(loaded)), tuple(sorted(references))))
                if position < len(transcript) and transcript[position]['action'] == action:
                    position += 1
        elif kind == 'finish_rejected':
            if position >= len(transcript) or transcript[position] != {'action':e['action'],'observation':e['observation']}:
                raise ValueError('Rejected finish feedback differs from audit transcript')
            if plan.get('finish_policy') != 'validated' or e['rejection'] > 2:
                raise ValueError('Invalid corrective opportunity')
            eligible = [r for r in candidates.values() if score_candidate(r) is not None]
            selected = min(eligible,key=score_candidate) if eligible else None
            if selected is not None and score_candidate(selected)[0] == 0:
                raise ValueError('Rejected finish despite satisfied goals')
            if e['observation']['candidate_id'] != (selected['id'] if selected else None):
                raise ValueError('Finish feedback selected wrong candidate')
            if e['observation']['verification'] != (compact(selected['verification']) if selected else None):
                raise ValueError('Finish feedback lost actual verifier evidence')
            position += 1
        elif kind == 'skill_loaded':
            loaded.add(e['skill_name'])
        elif kind == 'reference_loaded':
            references.add(e['skill_name'])
        elif kind == 'tool_result':
            if tokens > plan['limits']['tokens']:
                raise ValueError('Tool executed after token overrun')
            if plan.get('budget_policy',{}).get('mode') == 'economic' and cost > plan['budget_policy']['cost_limit_usd']:
                raise ValueError('Tool executed after economic overrun')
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
    if plan.get('budget_policy',{}).get('prices') and not math.isclose(cost, receipt['cost_usd'], rel_tol=0, abs_tol=1e-12):
        raise ValueError('Receipt monetary cost differs from measured usage')
    if 'termination_detail' in receipt and receipt['termination_detail'] != budgets.termination_detail(receipt['stop_reason'], next((e['cause'] for e in reversed(events) if e['event_type']=='budget_guard'), None)):
        raise ValueError('Detailed stop reason mismatch')
    return {'contexts': contexts, 'usage_events': calls, 'domain_calls': domain, 'pass': True}

