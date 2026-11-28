"""Explicit token versus monetary budget policies; never infer future cache hits."""
from decimal import Decimal
import math


def validate_prices(prices):
    if not isinstance(prices, dict) or set(prices) != {'input', 'cached', 'output'}:
        raise ValueError('Prices require input/cached/output rates per million tokens')
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0 for v in prices.values()):
        raise ValueError('Prices must be finite and nonnegative')
    if prices['input'] <= 0 or prices['output'] <= 0:
        raise ValueError('Input/output prices must be positive')


def usage_cost(usage, prices):
    validate_prices(prices)
    i, o, h = usage['tokens_in'], usage['tokens_out'], usage['cache_read']
    if any(type(v) is not int or v < 0 for v in (i, o, h)) or h > i:
        raise ValueError('Complete, valid token/cache usage is required for monetary accounting')
    return float((Decimal(i-h)*Decimal(str(prices['input'])) + Decimal(h)*Decimal(str(prices['cached'])) +
                  Decimal(o)*Decimal(str(prices['output']))) / Decimal(1000000))


def request_cost_upper(input_tokens, output_tokens, prices):
    # All input is reserved at the cache-miss rate. Observed hits are charged afterwards.
    return usage_cost({'tokens_in': input_tokens, 'tokens_out': output_tokens, 'cache_read': 0}, prices)


def output_allowance(remaining_usd, input_tokens, prices):
    reserve = request_cost_upper(input_tokens, 0, prices)
    return max(0, int((Decimal(str(remaining_usd))-Decimal(str(reserve))) * Decimal(1000000) /
                      Decimal(str(prices['output']))))


def visible_budget(mode, cost, cap):
    return {'policy': mode, 'remaining_usd': None if cost is None else max(0.0, cap-cost),
            'limit_usd': cap, 'currency': 'USD', 'cache_reserve': 'all_next_input_as_miss'}


def termination_detail(reason, guard=None):
    if reason == 'token_limit':
        return {'next_request_estimate': 'token_estimate', 'remaining_floor': 'token_remaining_floor',
                'observed_overrun': 'token_actual_overrun'}.get(guard, 'token_unspecified')
    if reason == 'cost_limit':
        return {'cost_request_estimate': 'cost_estimate', 'cost_observed_overrun': 'cost_actual_overrun'}.get(guard, 'cost_unspecified')
    if reason == 'action_limit':
        return {'domain_call_limit': 'domain_call_limit', 'controller_step_limit': 'controller_step_limit', 'modification_limit': 'modification_limit'}.get(guard, 'action_unspecified')
    return {'no_progress': 'protected_no_progress', 'repeated_action': 'protected_repeat',
            'finished': 'model_or_controller_finish', 'escalated': 'explicit_escalation',
            'controller_error': 'execution_error', 'workflow_complete': 'workflow_complete'}.get(reason, reason)


def resolve_entry_profile(profile, mode=None, token_budget=None):
    """Separate reproducible benchmark defaults from an explicit monetary product entry."""
    if profile not in {'benchmark', 'product'}:
        raise ValueError('Unknown entry profile')
    selected = mode or ('economic' if profile == 'product' else 'tokens')
    raw = token_budget if token_budget is not None else (64000 if selected == 'economic' else 16000)
    return {'budget_mode': selected, 'token_budget': raw}
