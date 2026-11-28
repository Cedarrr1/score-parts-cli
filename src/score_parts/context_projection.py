"""Experimental state projection. Audit history and model input are separate records."""
import copy
import hashlib
import json
from . import skill_library

CONTEXT_MODES = ('legacy', 'history_state', 'projection_state')
FIELDS = ('task', 'source_summary', 'candidates', 'best_candidate_id', 'attempted_layouts',
          'loaded_skills', 'loaded_references', 'resources', 'guards', 'action_memory')


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def make_state_card(workbench, *, task, loaded, references, usage, api_calls, domain_calls,
                    no_progress, load_policy, load_acks, seen, limits, compact, best, budget=None, knowledge_placement="duplicate"):
    candidates = []
    for record in workbench.candidates.values():
        candidates.append({key: compact(record[key]) for key in
                           ('id', 'parent', 'layout', 'hashes', 'verification')})
    card = {
        'task': {**copy.deepcopy(task), 'source_sha256': workbench.source_hash},
        'source_summary': copy.deepcopy(workbench.info),
        'candidates': candidates,
        'best_candidate_id': best['id'] if best else None,
        'attempted_layouts': [{'content_sha256': content, 'scale': scale, 'margin_mm': margin}
                              for content, scale, margin in sorted(workbench.attempts)],
        'loaded_skills': {name: skill_library.body(name) for name in sorted(loaded)},
        'loaded_references': {name: skill_library.reference(name) for name in sorted(references)},
        'resources': {
            'remaining_controller_requests': limits['controller_steps'] - api_calls,
            'remaining_domain_calls': limits['domain_calls'] - domain_calls,
            'remaining_modifications': limits['modifications'] - max(0, len(candidates) - 1),
            'remaining_tokens': limits['tokens'] - usage['tokens_in'] - usage['tokens_out']},
        'guards': {'no_progress': no_progress, 'load_policy': load_policy,
                   'load_acknowledgments': [list(x) for x in sorted(load_acks)]},
        'action_memory': [{'action': json.loads(signature), 'candidate_state_sha256': state,
                           'loaded_skills': list(names), 'loaded_references': list(refs)}
                          for signature, state, names, refs in sorted(seen)]}
    if knowledge_placement == "system_only":
        card['loaded_skills'] = {name: {"location": "system"} for name in sorted(loaded)}
        card['loaded_references'] = {name: {"location": "system"} for name in sorted(references)}
    if budget is not None:
        card["resources"]["cost_budget"] = copy.deepcopy(budget)
    return card


def validate_card(card, **state):
    expected = make_state_card(**state)
    if set(card) != set(FIELDS) or card != expected:
        raise ValueError('Model state projection differs from authoritative state')
    # Empty collections are correct before extraction/loading and in the none arm.
    if any(value < 0 for value in card['resources'].values() if isinstance(value, (int, float))):
        raise ValueError('Negative resource in state projection')


def model_history(history, card, mode):
    if mode == 'history_state':
        return copy.deepcopy(history) + [{'state_card': copy.deepcopy(card)}]
    if mode == 'projection_state':
        recent = [copy.deepcopy(history[-1])] if len(history) > 2 else []
        return copy.deepcopy(history[:2]) + [{'state_card': copy.deepcopy(card)}] + recent
    if mode == 'legacy':
        return history
    raise ValueError('Unknown context mode')


def input_estimate(payload_bytes, previous_input=None, previous_bytes=None):
    """Use the current byte upper estimate too, so a shrinking projection can recover."""
    upper = payload_bytes + 512
    if previous_input is None:
        return upper
    return min(upper, previous_input + max(0, payload_bytes - previous_bytes) + 512)
