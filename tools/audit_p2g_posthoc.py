"""Post-hoc independent audit with SHA-256-identical artifact certificate reuse.
Original frozen auditor is unchanged. Every actual file is hashed before reuse.
"""
import copy,hashlib,json,math
from pathlib import Path
from decimal import Decimal
from score_parts.agent import compact,score_candidate,control_schemas
from score_parts.agent_tools import sha,tool_schemas
from score_parts.engine import inspect_score
from score_parts.verifier import verify_part as original_verify_part
from score_parts.evaluation import artifact_evidence


_CERTIFICATES = {}
_CERTIFICATE_COUNTS = {'fresh': 0, 'reused': 0}

def verify_part(score, part, part_id, pdf, *, max_pages=None):
    key=(sha(score),sha(part),part_id,sha(pdf),max_pages)
    if key in _CERTIFICATES:
        _CERTIFICATE_COUNTS['reused']+=1
        return copy.deepcopy(_CERTIFICATES[key])
    result=original_verify_part(score,part,part_id,pdf,max_pages=max_pages)
    _CERTIFICATE_COUNTS['fresh']+=1
    if result['hard_pass'] and not result['execution_error']:_CERTIFICATES[key]=copy.deepcopy(result)
    return result

def verifier_cache_info():return dict(_CERTIFICATE_COUNTS,unique_certificates=len(_CERTIFICATES),key='source/xml/pdf SHA256 + part ID + max_pages; frozen verifier/runtime')


def signature(report):
    if not report or report.get('execution_error') or not report.get('hard_pass') or report.get('coverage',{}).get('pdf_geometry')!='checked':return 'verification_failed'
    codes={x['code'] for x in report['findings']}-{'page_turn_review'}
    if not codes:return 'satisfied'
    if codes-{'E_PAGE_LIMIT','edge_ink','tight_margin','sparse_last_page'}:return 'unsupported'
    if codes=={'E_PAGE_LIMIT'}:return 'page_only'
    return 'mixed' if 'E_PAGE_LIMIT' in codes else 'geometry_only'


def selected(candidates):
    valid=[r for r in candidates.values() if r.get('verification') and r['verification']['hard_pass']]
    return min(valid,key=score_candidate) if valid else None


def audit_run(folder, *, fresh=True):
    folder=Path(folder);read=lambda name:json.loads((folder/name).read_text(encoding='utf-8'))
    p=read('plan.json');r=read('receipt.json');transcript=read('transcript.json')
    events=[json.loads(s) for s in (folder/'events.jsonl').read_text(encoding='utf-8').splitlines()]
    if p['controller']!='repair' or p['skills']!='none':raise ValueError('Wrong controller')
    if p['context_mode']!='history_state' or p['limits']['domain_calls']!=12 or p['limits']['modifications']!=3 or p['limits']['controller_steps']!=21:raise ValueError('Limits drift')
    if sha(p['source'])!=p['source_sha256']:raise ValueError('Source changed')
    if r['reviewed'] or r['packaged']:raise ValueError('Delivery flags')
    system=transcript[0];task={'task':{'part_id':p['part_id'],'max_pages':p['max_pages'],'initial_layout':p['initial_layout']}}
    if hashlib.sha256(system['system'].encode()).hexdigest()!=p['system_sha256'] or transcript[1]!=task:raise ValueError('Initial transcript drift')
    history=[system,task];candidates={};attempts=set();seen=set();domain=calls=steps=tokens=cache=outputs=no_progress=rule_mods=rejections=0
    previous_input=previous_bytes=None;cost=Decimal(0);rates=p['budget_policy']['prices'];actor='runtime';dispatch=None;handoffs=0;pending=None
    last_decision=None;action_executor=None;hashes={str(folder/n):sha(folder/n) for n in ['plan.json','receipt.json','events.jsonl','transcript.json']}
    def resource():return {'domain_calls':domain,'model_requests':calls,'repair_decisions':steps,'modifications':max(0,len(candidates)-1),'tokens':tokens}
    for e in events:
        kind=e['event_type'];best=selected(candidates)
        if kind=='dispatch':
            if dispatch is not None or domain!=2:raise ValueError('Invalid dispatch phase')
            report=best['verification'] if best else list(candidates.values())[-1]['verification']
            actual=signature(report)
            expected='runtime' if actual in {'satisfied','verification_failed','unsupported'} else (('rules' if actual=='page_only' else 'model') if p['repair_strategy']=='routed' else ('model' if p['repair_strategy']=='model' else 'rules'))
            if e['signature']!=actual or e['actor']!=expected or e['resources']!=resource() or e['finding_codes']!=sorted({x['code'] for x in report['findings']}) or e['candidate_id']!=(best['id'] if best else None):raise ValueError('Forged dispatch signature/actor/resources')
            dispatch=actual;actor=expected
        elif kind=='failure_signature':
            report=best['verification'] if best else list(candidates.values())[-1]['verification']
            if e['signature']!=signature(report) or e['actor']!=actor or e['candidate_id']!=(best['id'] if best else None) or e['finding_codes']!=sorted({x['code'] for x in report['findings']}):raise ValueError('Forged signature evolution')
        elif kind=='handoff':
            if p['repair_strategy']!='rule_once_then_model' or handoffs or actor!='rules' or rule_mods!=1 or no_progress>=2 or len(candidates)-1>=3:raise ValueError('Invalid handoff')
            if e['from_actor']!='rules' or e['to_actor']!='model' or e['resources']!=resource() or e['reason']!='one_rule_modification_unmet' or e['candidate_id']!=best['id']:raise ValueError('Handoff lost state')
            actor='model';handoffs+=1
        elif kind=='model_context':
            if actor!='model' or pending is not None:raise ValueError('Unexpected model request')
            snap=folder/e['snapshot']
            if not snap.resolve().is_relative_to(folder.resolve()) or sha(snap)!=e['snapshot_sha256']:raise ValueError('Snapshot identity')
            payload=json.loads(snap.read_text(encoding='utf-8'));hashes[str(snap)]=sha(snap)
            card={'task':{**task['task'],'source_sha256':p['source_sha256']},'source_summary':inspect_score(Path(p['source'])),
                  'candidates':[{k:compact(v[k]) for k in ['id','parent','layout','hashes','verification']} for v in candidates.values()],
                  'best_candidate_id':best['id'] if best else None,'attempted_layouts':[{'content_sha256':h,'scale':s,'margin_mm':m} for h,s,m in sorted(attempts)],
                  'loaded_skills':{},'loaded_references':{},
                  'resources':{'remaining_controller_requests':21-steps,'remaining_domain_calls':12-domain,'remaining_modifications':3-max(0,len(candidates)-1),'remaining_tokens':p['limits']['tokens']-tokens},
                  'guards':{'no_progress':no_progress,'load_policy':'strict','load_acknowledgments':[]},
                  'action_memory':[{'action':json.loads(a),'candidate_state_sha256':b,'loaded_skills':[],'loaded_references':[]} for a,b,_,_ in sorted(seen)]}
            cap=p['budget_policy']['cost_limit_usd']
            if cap is not None:card['resources']['cost_budget']={'policy':p['budget_policy']['mode'],'remaining_usd':max(0,cap-float(cost)),'limit_usd':cap,'currency':'USD','cache_reserve':'all_next_input_as_miss'}
            if payload!={'history':history+[{'state_card':card}],'tools':tool_schemas()+control_schemas('none','preloaded')}:raise ValueError('Model input state/history/tools mismatch')
            digest=hashlib.sha256(json.dumps(card,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
            size=len(json.dumps(payload['history'],ensure_ascii=False).encode())+len(json.dumps(payload['tools']).encode())
            estimate=size+512 if previous_input is None else min(size+512,previous_input+max(0,size-previous_bytes)+512)
            remaining=p['limits']['tokens']-tokens;allowed=min(1024,max(256,remaining-estimate))
            if p['budget_policy']['mode']=='economic':
                reserve=(Decimal(estimate)*Decimal(str(rates['input']))+256*Decimal(str(rates['output'])))/1000000
                if reserve>Decimal(str(cap))-cost:raise ValueError('Unfunded money request')
                allowed=min(allowed,int(((Decimal(str(cap))-cost-Decimal(estimate)*Decimal(str(rates['input']))/1000000)*1000000/Decimal(str(rates['output'])))))
            if estimate+256>remaining or e['input_estimate']!=estimate or e['payload_bytes']!=size or e['state_sha256']!=digest or e['repair_decisions_before']!=steps or e['max_output_tokens']!=allowed:raise ValueError('Request reservation mismatch')
            pending=allowed;steps+=1
        elif kind=='model_usage':
            if pending is None:raise ValueError('Usage without reservation')
            i,o,h=[e[k] for k in ['tokens_in','tokens_out','cache_read']]
            if any(type(x)is not int or x<0 for x in [i,o,h]) or h>i or o>pending:raise ValueError('Invalid usage')
            tokens+=i+o;outputs+=o;cache+=h;calls+=1;previous_input=i;previous_bytes=size
            if rates:
                cost+=(Decimal(i-h)*Decimal(str(rates['input']))+Decimal(h)*Decimal(str(rates['cached']))+Decimal(o)*Decimal(str(rates['output'])))/1000000
                if not math.isclose(float(cost),e['cost_usd'],abs_tol=1e-12,rel_tol=0):raise ValueError('Monetary usage mismatch')
            pending=None
        elif kind=='model_usage_unavailable':raise ValueError('Incomplete model usage')
        elif kind=='decision':
            action=e['action'];ex=e['executor']
            if tokens>p['limits']['tokens'] or no_progress>=2 or domain>=12 or len(candidates)-1>=3:raise ValueError('Decision beyond protection')
            if ex!=actor:raise ValueError('Wrong decision executor')
            if ex=='rules':
                steps+=1
                codes={x['code'] for x in best['verification']['findings']}
                opts=[(70,15),(70,18),(65,18)] if codes&{'edge_ink','tight_margin'} else [(65,12),(60,12),(60,15)]
                choice=next(((s,m) for s,m in opts if (s,m) not in {(s,m) for _,s,m in attempts}),None)
                expected={'tool':'apply_layout_patch','arguments':{'candidate_id':best['id'],'scale':choice[0],'margin_mm':choice[1]}} if choice else None
                if action!=expected:raise ValueError('Rule search order mismatch')
            if e['repair_decision']!=steps or steps>21:raise ValueError('Decision step mismatch')
            if action['tool'] not in {s['name'] for s in tool_schemas()+control_schemas('none','preloaded')}:raise ValueError('Unavailable tool executed')
            last_decision=action;action_executor=ex
        elif kind=='tool_result':
            action={'tool':e['tool_name']}
            if e['arguments']:action['arguments']=e['arguments']
            if e['executor']=='bootstrap':
                expected={'tool':'extract_part'} if domain==0 else {'tool':'render_part','arguments':{'candidate_id':'c000',**p['initial_layout']}}
                if action!=expected or domain>=2:raise ValueError('Bootstrap mismatch')
            else:
                if action['tool']!=last_decision['tool'] or e['arguments']!=last_decision.get('arguments',{}) or e['executor']!=action_executor:raise ValueError('Tool lacks matching decision')
                action=copy.deepcopy(last_decision)
                fprint=json.dumps([(v['id'],v['layout'],v['verification']) for v in candidates.values()],sort_keys=True)
                key=(json.dumps(action,sort_keys=True),hashlib.sha256(fprint.encode()).hexdigest(),(),())
                if key in seen:raise ValueError('Repeated action executed')
                seen.add(key)
            before=score_candidate(best)[:3] if best else None
            domain+=1
            for v in e['result'].get('artifacts',[]):
                candidates[v['id']]=copy.deepcopy(v)
                if v.get('layout'):attempts.add((v['hashes']['xml'],v['layout']['scale'],v['layout']['margin_mm']))
                for ext,h in v['hashes'].items():
                    path=Path(v[ext])
                    if not path.resolve().is_relative_to(folder.resolve()) or sha(path)!=h:raise ValueError('Candidate path/hash changed')
                    hashes[str(path)]=h
                if fresh and v.get('layout'):
                    check=verify_part(Path(p['source']),Path(v['xml']),p['part_id'],Path(v['pdf']),max_pages=p['max_pages'])
                    if check!=v['verification']:raise ValueError('Historical candidate verifier mismatch')
            best=selected(candidates)
            if action['tool']=='apply_layout_patch' and e['tool_ok'] and not e['arguments'].get('dry_run'):
                after=score_candidate(best)[:3] if best else None
                no_progress=no_progress+1 if before is not None and (after is None or after>=before) else 0
                if e['executor']=='rules':rule_mods+=1
            history.append({'action':action,'observation':compact(e['result'])})
        elif kind=='finish_rejected':
            rejections+=1
            if actor!='model' or e['rejection']!=rejections or rejections>2 or e['action']!=last_decision or last_decision.get('tool')!='finish' or last_decision.get('arguments',{}):raise ValueError('Invalid finish feedback')
            if e['observation']['candidate_id']!=best['id'] or e['observation']['verification']!=compact(best['verification']) or signature(best['verification'])=='satisfied':raise ValueError('Feedback evidence mismatch')
            history.append({'action':e['action'],'observation':e['observation']})
        elif kind=='budget_guard':
            if e['cause']=='next_request_estimate' and e['input_estimate']+256<=p['limits']['tokens']-tokens:raise ValueError('False token rejection')
            if e['cause']=='modification_limit' and len(candidates)-1<3:raise ValueError('False modification rejection')
        elif kind=='final_verification':
            v=e['result']['artifacts'][0] if e['result'].get('artifacts') else None
            if not v or not best or e['candidate_id']!=best['id'] or v!=best:raise ValueError('Final verification mismatch')
        elif kind=='error':raise ValueError('Execution error in completed trial')
    if history!=transcript:raise ValueError('Audit transcript mismatch')
    if pending is not None or dispatch!=r['initial_signature'] or domain!=r['domain_calls'] or calls!=r['controller_calls'] or steps!=r['repair_decisions'] or no_progress!=r['no_progress'] or rejections!=r['finish_rejections'] or actor!=r['final_actor']:raise ValueError('Receipt counter mismatch')
    if tokens!=r['usage']['tokens_in']+r['usage']['tokens_out'] or cache!=r['usage']['cache_read'] or outputs!=r['usage']['tokens_out']:raise ValueError('Receipt usage mismatch')
    if tokens>p['limits']['tokens'] or steps>21 or domain>12 or len(candidates)-1>3:raise ValueError('Actual trial limit exceeded')
    if rates and not math.isclose(float(cost),r['cost_usd'],rel_tol=0,abs_tol=1e-12):raise ValueError('Receipt cost mismatch')
    best=selected(candidates);satisfied=bool(best and signature(best['verification'])=='satisfied')
    if r['geometric_pass']!=satisfied or r['hard_pass']!=bool(best) or r['selected_candidate']!=(best['id'] if best else None):raise ValueError('Receipt outcome mismatch')
    if satisfied and (r['stop_reason']!='verified_complete' or r['completion_actor']!='runtime'):raise ValueError('Incorrect completion attribution')
    if r['stop_reason']=='verified_complete' and not satisfied:raise ValueError('False completion')
    if r['model_initiated_escalation']!=(r['stop_reason']=='escalated'):raise ValueError('Escalation attribution')
    if best:
        for ext,item in r['artifacts'].items():
            actual=folder/item['path']
            if not actual.resolve().is_relative_to(folder.resolve()) or sha(actual)!=item['sha256']:raise ValueError('Final artifact changed')
        if fresh and verify_part(Path(p['source']),Path(best['xml']),p['part_id'],Path(best['pdf']),max_pages=p['max_pages'])!=r['verification']:raise ValueError('Final verifier mismatch')
    if any(sha(f)!=h for f,h in hashes.items()):raise ValueError('Audit input changed')
    return {'pass':True,'contexts':calls,'domain_calls':domain,'repair_decisions':steps,'handoffs':handoffs,'input_hashes':hashes}
