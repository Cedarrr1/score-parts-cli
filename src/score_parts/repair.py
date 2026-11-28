"""Evidence-only failure signatures and bounded repair strategies (experimental)."""
from __future__ import annotations
import copy
import hashlib
import json
import math
import time
from pathlib import Path
from .agent_tools import Workbench, TOOL_NAMES, tool_schemas, write_json, sha
from .agent import compact, control_schemas, score_candidate, best_candidate
from . import context_projection as projection
from . import budget_policy as budgets

STRATEGIES = ('routed', 'rules', 'model', 'rule_once_then_model')
GEOMETRY = frozenset({'edge_ink', 'tight_margin', 'sparse_last_page'})
SIGNATURE_VERSION = 'failure-signature-v1'


def classify_failure(report):
    """No task metadata or calibration enters this function."""
    if not isinstance(report, dict) or report.get('execution_error') or not report.get('hard_pass'):
        return 'verification_failed'
    if report.get('coverage', {}).get('pdf_geometry') != 'checked' or not isinstance(report.get('findings'), list):
        return 'verification_failed'
    codes = {f.get('code') for f in report['findings']} - {'page_turn_review'}
    if not codes:
        return 'satisfied'
    if codes - GEOMETRY - {'E_PAGE_LIMIT'}:
        return 'unsupported'
    if codes == {'E_PAGE_LIMIT'}:
        return 'page_only'
    return 'mixed' if 'E_PAGE_LIMIT' in codes else 'geometry_only'


def initial_actor(strategy, signature):
    if strategy not in STRATEGIES:
        raise ValueError('Unknown repair strategy')
    if signature in {'satisfied', 'unsupported', 'verification_failed'}:
        return 'runtime'
    return ('rules' if signature == 'page_only' else 'model') if strategy == 'routed' else ('model' if strategy == 'model' else 'rules')


def rule_action(best, attempts):
    codes = {f['code'] for f in best['verification']['findings']}
    options = [(70, 15), (70, 18), (65, 18)] if codes & {'edge_ink', 'tight_margin'} else [(65, 12), (60, 12), (60, 15)]
    tried = {(s, m) for _, s, m in attempts}
    for scale, margin in options:
        if (scale, margin) not in tried:
            return {'tool': 'apply_layout_patch', 'arguments': {'candidate_id': best['id'], 'scale': scale, 'margin_mm': margin}}
    return None


def system_prompt(part_id):
    # Exact none-mode agent prompt; no skill text or new routing instructions.
    return ('You control restricted score-part tools. Source is read-only. Use candidate IDs. '
            'Choose exactly one tool call, then re-evaluate its observation before the next action. '
            'Extract then render; inspect automatic verification before choosing the next tool. '
            'Layout cannot fix musical content. Finish when geometric targets are met, otherwise escalate. '
            'Musical page turns and pitch-mode interpretation remain unchecked. '
            'Budget: 12 domain tools, 3 layout modifications; source part=' + part_id + '. ')


def run_repair(source, part_id, output, *, repair_strategy='routed', adapter=None, max_pages=None,
               initial_layout=None, token_budget=16000, prices=None, task_id=None, repeat=0,
               budget_mode='tokens', cost_limit_usd=None, raw_safety_tokens=None, projection_spec_sha256=None):
    if repair_strategy not in STRATEGIES:
        raise ValueError('Unknown repair strategy')
    if type(token_budget) is not int or token_budget < 1024:
        raise ValueError('Token budget must be at least1024')
    if max_pages is not None and (type(max_pages) is not int or max_pages < 1):
        raise ValueError('max_pages must be positive')
    if budget_mode not in {'tokens', 'economic'}:
        raise ValueError('Unknown budget mode')
    if prices is not None:
        budgets.validate_prices(prices)
    if budget_mode == 'economic' and (prices is None or cost_limit_usd is None):
        raise ValueError('Economic policy requires prices and cost_limit_usd')
    if cost_limit_usd is not None and (isinstance(cost_limit_usd, bool) or not isinstance(cost_limit_usd, (int, float)) or not math.isfinite(cost_limit_usd) or cost_limit_usd <= 0):
        raise ValueError('Cost limit must be finite and positive')
    if raw_safety_tokens is not None and (type(raw_safety_tokens) is not int or raw_safety_tokens < token_budget):
        raise ValueError('Raw safety cap must cover token cap')
    layout = dict(initial_layout or {'scale': 70, 'margin_mm': 12})
    if set(layout) != {'scale', 'margin_mm'} or type(layout['scale']) is not int or type(layout['margin_mm']) is not int or layout['scale'] not in (70,65,60) or layout['margin_mm'] not in (12,15,18):
        raise ValueError('Unsupported initial layout')
    output = Path(output).resolve(); output.mkdir(parents=True, exist_ok=False)
    started = time.monotonic()
    wb = Workbench(source, part_id, output/'candidates', max_pages=max_pages)
    history = [{'system': system_prompt(part_id)}, {'task': {'part_id': part_id, 'max_pages': max_pages, 'initial_layout': layout}}]
    schemas = tool_schemas() + control_schemas('none', 'preloaded')
    plan = {'schema_version': 2, 'controller': 'repair', 'repair_strategy': repair_strategy, 'skills': 'none',
            'run_id': output.name, 'task_id': task_id, 'repeat': repeat, 'source': str(wb.source), 'source_sha256': wb.source_hash,
            'part_id': part_id, 'max_pages': max_pages, 'initial_layout': layout, 'context_mode': 'history_state',
            'limits': {'domain_calls': 12, 'modifications': 3, 'tokens': token_budget, 'controller_steps': 21},
            'signature_version': SIGNATURE_VERSION, 'model_configuration': getattr(adapter, 'configuration', None),
            'budget_policy': {'mode': budget_mode, 'prices': prices, 'cost_limit_usd': cost_limit_usd, 'raw_safety_tokens': raw_safety_tokens or token_budget},
            'projection_spec_sha256': projection_spec_sha256, 'load_policy': 'strict', 'finish_policy': 'validated',
            'system_sha256': hashlib.sha256(history[0]['system'].encode()).hexdigest(), 'provenance': wb.provenance()}
    write_json(output/'plan.json', plan)
    usage = {'tokens_in': 0, 'tokens_out': 0, 'cache_read': 0, 'cache_write': None}
    seq = domain = calls = steps = no_progress = rejections = rule_mods = 0
    seen = set(); previous_input = previous_bytes = None
    cost = 0.0 if prices is not None else None
    actor = 'runtime'; initial_signature = None; stop = 'controller_error'; last_guard = None; completed_by = None
    usage_complete = True; local_fault = False

    def event(kind, **fields):
        nonlocal seq, last_guard
        seq += 1
        if kind == 'budget_guard': last_guard = fields['cause']
        with (output/'events.jsonl').open('a', encoding='utf-8') as f:
            f.write(json.dumps({'schema_version': 1, 'run_id': output.name, 'task_id': task_id, 'repeat': repeat,
                               'turn': seq, 'event_type': kind, 'wall_ms': round((time.monotonic()-started)*1000), **fields}, ensure_ascii=False)+'\n')

    def resources():
        return {'domain_calls': domain, 'model_requests': calls, 'repair_decisions': steps,
                'modifications': max(0, len(wb.candidates)-1), 'tokens': usage['tokens_in']+usage['tokens_out']}

    def observe(action, executor):
        nonlocal domain, no_progress, rule_mods, local_fault
        old = best_candidate(wb); before = score_candidate(old)[:3] if old else None
        domain += 1
        result = wb.call(action['tool'], action.get('arguments', {}))
        if action['tool'] == 'apply_layout_patch' and result['ok'] and not action.get('arguments', {}).get('dry_run'):
            best = best_candidate(wb); after = score_candidate(best)[:3] if best else None
            no_progress = no_progress+1 if before is not None and (after is None or after >= before) else 0
            if executor == 'rules': rule_mods += 1
        if not result['ok'] and result['error_code'] not in {'E_REPEAT_ACTION','E_REPAIR_LIMIT'}:local_fault = True
        if any(r.get('verification') is not None and (r['verification'].get('execution_error') or not r['verification'].get('hard_pass')) for r in result.get('artifacts', [])):local_fault = True
        event('tool_result', tool_name=action['tool'], arguments=action.get('arguments', {}), tool_ok=result['ok'], result=copy.deepcopy(result), executor=executor)
        history.append({'action': copy.deepcopy(action), 'observation': compact(result)})
        return result

    try:
        for action in [{'tool':'extract_part'}, {'tool':'render_part', 'arguments':{'candidate_id':'c000', **layout}}]:
            if not observe(action, 'bootstrap')['ok']:
                raise ValueError('Bootstrap tool failed')
        latest_signature = None
        while True:
            best = best_candidate(wb)
            report = best['verification'] if best else (next(reversed(wb.candidates.values()))['verification'] if wb.candidates else None)
            sig = classify_failure(report)
            if initial_signature is None:
                initial_signature = sig; actor = initial_actor(repair_strategy, sig)
                event('dispatch', version=SIGNATURE_VERSION, signature=sig, finding_codes=sorted({f['code'] for f in (report or {}).get('findings', [])}),
                      candidate_id=best['id'] if best else None, actor=actor, strategy=repair_strategy, resources=resources())
            if sig != latest_signature:
                event('failure_signature', signature=sig, candidate_id=best['id'] if best else None,
                      finding_codes=sorted({f['code'] for f in (report or {}).get('findings', [])}), actor=actor)
                latest_signature = sig
            if local_fault or sig == 'verification_failed':stop='verification_failed';break
            if sig == 'unsupported':stop='unsupported_findings';break
            if sig == 'satisfied':stop='verified_complete';completed_by='runtime';break
            if no_progress >= 2:stop='no_progress';event('runtime_guard', cause='no_progress', no_progress=no_progress);break
            if domain >= 12 or steps >= 21 or len(wb.candidates)-1 >= 3:
                stop='action_limit';event('budget_guard',cause='modification_limit' if len(wb.candidates)-1 >= 3 else ('domain_call_limit' if domain>=12 else 'controller_step_limit'));break
            remaining = token_budget-usage['tokens_in']-usage['tokens_out']
            if remaining < 512:stop='token_limit';event('budget_guard',cause='remaining_floor',remaining_tokens=remaining);break
            if repair_strategy=='rule_once_then_model' and actor=='rules' and rule_mods:
                event('handoff',from_actor='rules',to_actor='model',reason='one_rule_modification_unmet',candidate_id=best['id'],resources=resources())
                actor='model'
            if actor=='rules':
                action=rule_action(best,wb.attempts)
                if action is None:stop='rule_options_exhausted';break
                steps+=1
                event('decision',action=action,executor='rules',repair_decision=steps)
            else:
                if adapter is None:
                    from .model_adapter import APIController
                    adapter=APIController()
                    plan['model_configuration']=adapter.configuration;write_json(output/'plan.json',plan)
                state=dict(workbench=wb,task=history[1]['task'],loaded=set(),references=set(),usage=usage,api_calls=steps,
                           domain_calls=domain,no_progress=no_progress,load_policy='strict',load_acks=set(),seen=seen,
                           limits=plan['limits'],compact=compact,best=best,
                           budget=budgets.visible_budget(budget_mode,cost,cost_limit_usd) if cost_limit_usd is not None else None)
                card=projection.make_state_card(**state);projection.validate_card(card,**state)
                context=projection.model_history(history,card,'history_state')
                size=len(json.dumps(context,ensure_ascii=False).encode())+len(json.dumps(schemas).encode())
                estimate=projection.input_estimate(size,previous_input,previous_bytes)
                if estimate+256>remaining:stop='token_limit';event('budget_guard',cause='next_request_estimate',input_estimate=estimate,output_reserve=256,remaining_tokens=remaining);break
                allowance=min(1024,max(256,remaining-estimate))
                if budget_mode=='economic':
                    if cost is None:raise ValueError('Complete monetary usage unavailable')
                    reserve=budgets.request_cost_upper(estimate,256,prices)
                    if reserve>cost_limit_usd-cost:stop='cost_limit';event('budget_guard',cause='cost_request_estimate',input_estimate=estimate,remaining_usd=cost_limit_usd-cost,request_cost_upper_usd=reserve);break
                    allowance=min(allowance,budgets.output_allowance(cost_limit_usd-cost,estimate,prices))
                (output/'model-inputs').mkdir(exist_ok=True)
                path=output/'model-inputs'/f'{calls+1:03d}.json';write_json(path,{'history':context,'tools':schemas})
                event('model_context',snapshot=str(path.relative_to(output)),snapshot_sha256=sha(path),state_sha256=projection.digest(card),payload_bytes=size,input_estimate=estimate,max_output_tokens=allowance,repair_decisions_before=steps)
                calls+=1;steps+=1
                try: action=adapter.next_action(context,schemas,allowance)
                finally:
                    last=getattr(adapter,'last_usage',None)
                    if last:
                        try:
                            measured=budgets.usage_cost(last,prices or {'input':1,'cached':1,'output':1})
                            previous_input=last['tokens_in'];previous_bytes=size
                            for k in ['tokens_in','tokens_out','cache_read']:usage[k]+=last[k]
                            if cost is not None:cost+=measured
                            event('model_usage',**last,cost_usd=cost)
                        except (ValueError,KeyError,TypeError):
                            usage_complete=False;cost=None;event('model_usage_unavailable');raise
                    else:
                        usage_complete=False;cost=None;event('model_usage_unavailable')
                if not usage_complete:raise ValueError('Provider usage unavailable; action not executed')
                if last['tokens_out']>allowance:raise ValueError('Output exceeds reserved allowance')
                if usage['tokens_in']+usage['tokens_out']>token_budget:stop='token_limit';event('budget_guard',cause='observed_overrun');break
                if budget_mode=='economic' and cost>cost_limit_usd:stop='cost_limit';event('budget_guard',cause='cost_observed_overrun');break
                event('decision',action=action,executor='model',repair_decision=steps)
                if getattr(adapter,'last_response_meta',None):event('model_response',**adapter.last_response_meta)
            if not isinstance(action,dict) or action.get('tool') not in {s['name'] for s in schemas}:raise ValueError('E_TOOL_UNAVAILABLE')
            name=action['tool'];args=action.get('arguments',{})
            if not isinstance(args,dict):raise ValueError('Invalid arguments')
            if name in {'finish','escalate'}:
                if name=='finish':
                    if args:raise ValueError('Invalid finish')
                    rejections+=1
                    obs={'ok':False,'error_code':'E_TARGET_UNMET','candidate_id':best['id'],'verification':compact(best['verification']),
                         'hint':'Covered geometric goals remain unmet. Use remaining budget for a repair or explicitly escalate. No extra budget is granted.'}
                    history.append({'action':action,'observation':obs});event('finish_rejected',action=action,observation=obs,rejection=rejections)
                    if rejections>=2:stop='finish_rejected';break
                    continue
                if set(args)!={'reason'} or not isinstance(args['reason'],str):raise ValueError('Invalid escalation')
                stop='escalated';completed_by='model';break
            fingerprint=json.dumps([(r['id'],r['layout'],r['verification']) for r in wb.candidates.values()],sort_keys=True)
            key=(json.dumps(action,sort_keys=True),hashlib.sha256(fingerprint.encode()).hexdigest(),(),())
            if key in seen:stop='repeated_action';event('runtime_guard',cause='repeated_action');break
            seen.add(key)
            result=observe(action,actor)
            if result['error_code']=='E_REPEAT_ACTION':stop='repeated_action';break
            if not result['ok']:stop='tool_error';break
    except Exception as exc:
        stop='controller_error';event('error',message=str(exc))
    best=best_candidate(wb)
    final_valid=True
    if best:
        fresh=wb.call('verify_part',{'candidate_id':best['id']})
        event('final_verification',candidate_id=best['id'],result=copy.deepcopy(fresh))
        if not fresh['ok'] or not best['verification']['hard_pass']:best=None;final_valid=False
    if not final_valid:stop='verification_failed';completed_by=None
    geometric=best is not None and classify_failure(best['verification'])=='satisfied'
    safe_stop=stop not in {'controller_error','tool_error','verification_failed','unsupported_findings','escalated'}
    status='awaiting_review' if geometric and safe_stop else 'escalated'
    kind=('completed' if stop=='verified_complete' else 'model_escalation' if stop=='escalated' else
          'budget_stop' if stop in {'action_limit','token_limit','cost_limit'} else
          'execution_error' if stop in {'controller_error','tool_error','verification_failed'} else 'runtime_stop')
    receipt={'schema_version':3,'run_id':output.name,'controller':'repair','repair_strategy':repair_strategy,'skills':'none',
             'initial_signature':initial_signature,'final_actor':actor,'completion_actor':completed_by,
             'status':status,'stop_reason':stop,'termination_kind':kind,'termination_detail':budgets.termination_detail(stop,last_guard),
             'model_initiated_escalation':stop=='escalated','hard_pass':best is not None,'geometric_pass':geometric,
             'review_required':True,'reviewed':False,'packaged':False,'selected_candidate':best['id'] if best else None,
             'verification':best['verification'] if best else None,
             'artifacts':{k:{'path':str(Path(best[k]).relative_to(output)),'sha256':sha(best[k])} for k in ['xml','pdf']} if best else {},
             'usage':usage if usage_complete else {k:None for k in usage},'usage_complete':usage_complete,'usage_available':bool(calls and usage_complete),
             'cost_usd':cost,'budget_policy':plan['budget_policy'],'domain_calls':domain,'controller_calls':calls,'repair_decisions':steps,
             'finish_rejections':rejections,'no_progress':no_progress,'wall_ms':round((time.monotonic()-started)*1000)}
    write_json(output/'receipt.json',receipt);write_json(output/'transcript.json',history);event('run_finished',receipt=receipt)
    (output/'report.md').write_text(f'# Repair run\n\nStrategy: {repair_strategy}\n\nStop: {stop}\n\nHuman review required. Musical coverage remains limited.\n',encoding='utf-8')
    return receipt
