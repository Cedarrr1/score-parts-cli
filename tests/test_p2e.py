import copy
import json
import sys
from pathlib import Path
import tempfile
import unittest
from score_parts.agent import run,ReplayController,control_schemas
from score_parts.budget_policy import usage_cost,request_cost_upper,termination_detail,validate_prices
from score_parts.engine import inspect_score
from test_product import MINIMAL
from frozen_skills import frozen_skills

PRICES={'input':.3,'cached':.006,'output':1.2}


class P2ETests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup);self.root=Path(temp.name)
        self.source=self.root/'source.musicxml';self.source.write_text(MINIMAL,encoding='utf-8')

    def test_cached_input_not_counted_twice_and_output_has_own_price(self):
        self.assertAlmostEqual(usage_cost({'tokens_in':1000,'tokens_out':100,'cache_read':800},PRICES),.0001848)
        self.assertAlmostEqual(request_cost_upper(1000,100,PRICES),.00042)
        for bad in (None,1001,-1):
            with self.assertRaises(ValueError):usage_cost({'tokens_in':1000,'tokens_out':10,'cache_read':bad},PRICES)
        for bad in (float('nan'),float('inf'),-1):
            with self.assertRaises(ValueError):validate_prices({**PRICES,'input':bad})

    def test_full_preloaded_hides_both_loaders_but_keeps_knowledge(self):
        records=[]
        class Aware(ReplayController):
            def next_action(inner,history,tools,max_output_tokens):
                records.append(copy.deepcopy((history,tools)))
                inner.last_usage={'tokens_in':0,'tokens_out':0,'cache_read':0,'cache_write':None}
                return super().next_action(history,tools,max_output_tokens)
        receipt=run(self.source,'P1',self.root/'fixed',controller='agent',skill_mode='full',context_mode='history_state',
                    adapter=Aware([{'tool':'extract_part'},{'tool':'render_part','arguments':{'candidate_id':'c000'}},{'tool':'finish'}]))
        self.assertTrue(receipt['geometric_pass']);self.assertEqual(receipt['stop_reason'],'finished')
        for history,tools in records:
            self.assertEqual({t['name'] for t in tools},{t['name'] for t in __import__('score_parts.agent_tools',fromlist=['tool_schemas']).tool_schemas()}|{'finish','escalate'})
            card=next(h['state_card'] for h in history if 'state_card' in h)
            self.assertEqual(len(card['loaded_skills']),3);self.assertEqual(len(card['loaded_references']),3)

    def test_unoffered_loader_is_rejected_not_silently_executed(self):
        receipt=run(self.source,'P1',self.root/'ghost',controller='agent',skill_mode='full',
                    adapter=ReplayController([{'tool':'load_skill','arguments':{'name':'score-extract'}}]))
        self.assertEqual(receipt['termination_kind'],'execution_error');self.assertEqual(receipt['domain_calls'],0)

    def test_historical_full_replay_and_new_tool_aware_replay_distinguished(self):
        class Aware(ReplayController):
            def next_action(inner,history,tools,max_output_tokens):
                if 'load_skill' in {t['name'] for t in tools}:return {'tool':'load_skill','arguments':{'name':'score-extract'}}
                return super().next_action(history,tools,max_output_tokens)
        actions=[{'tool':'extract_part'},{'tool':'render_part','arguments':{'candidate_id':'c000'}},{'tool':'finish'}]
        for visibility in ('legacy','preloaded'):
            r=run(self.source,'P1',self.root/visibility,controller='agent',skill_mode='full',adapter=Aware(actions),tool_visibility=visibility)
            self.assertEqual(r['hard_pass'],visibility=='preloaded')
            self.assertEqual(r['stop_reason'],'finished' if visibility=='preloaded' else 'repeated_action')

    def test_economic_actual_overrun_and_missing_usage_prevent_action(self):
        for cached in (0,None,999999):
            class Metered(ReplayController):
                model='metered'
                def next_action(inner,history,tools,max_output_tokens):
                    inner.last_usage={'tokens_in':10000,'tokens_out':10000,'cache_read':cached,'cache_write':None}
                    return {'tool':'extract_part'}
            f=self.root/('overrun-'+str(cached))
            r=run(self.source,'P1',f,controller='agent',adapter=Metered([]),token_budget=64000,
                  budget_mode='economic',cost_limit_usd=.0048,prices=PRICES)
            self.assertEqual(r['domain_calls'],0)
            self.assertEqual(r['termination_detail'],'cost_actual_overrun' if cached==0 else 'execution_error')

    def test_cost_reservation_assumes_cache_miss_and_records_direct_reason(self):
        class NotCalled(ReplayController):
            model='metered'
            def next_action(inner,*args):raise AssertionError('Unaffordable request must not occur')
        r=run(self.source,'P1',self.root/'estimate',controller='agent',adapter=NotCalled([]),token_budget=64000,
              budget_mode='economic',cost_limit_usd=.000001,prices=PRICES)
        self.assertEqual(r['controller_calls'],0);self.assertEqual(r['termination_detail'],'cost_estimate')

    def test_budget_metadata_is_visible_without_changing_raw_policy(self):
        class Inspect(ReplayController):
            def next_action(inner,history,tools,max_output_tokens):
                card=next(x['state_card'] for x in history if 'state_card' in x)
                self.assertEqual(card['resources']['cost_budget']['policy'],'tokens')
                self.assertEqual(card['resources']['remaining_tokens'],16000)
                inner.last_usage={'tokens_in':100,'tokens_out':10,'cache_read':50,'cache_write':None}
                return {'tool':'escalate','arguments':{'reason':'test'}}
        r=run(self.source,'P1',self.root/'visible',controller='agent',adapter=Inspect([]),context_mode='history_state',
              prices=PRICES,cost_limit_usd=.0048,raw_safety_tokens=64000)
        self.assertEqual(r['stop_reason'],'escalated');self.assertAlmostEqual(r['cost_usd'],.0000273)

    def test_repeat_modification_protection_still_stops_and_details_are_distinct(self):
        actions=[{'tool':'extract_part'},{'tool':'render_part','arguments':{'candidate_id':'c000','scale':70}},
                 {'tool':'apply_layout_patch','arguments':{'candidate_id':'c000','scale':70}}]
        r=run(self.source,'P1',self.root/'duplicate',controller='agent',adapter=ReplayController(actions))
        self.assertEqual(r['termination_detail'],'protected_repeat')
        self.assertNotEqual(termination_detail('token_limit','next_request_estimate'),termination_detail('token_limit','observed_overrun'))
        self.assertNotEqual(termination_detail('action_limit','domain_call_limit'),termination_detail('action_limit','controller_step_limit'))

    def test_factorial_schedule_is_concurrent_and_complete(self):
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
        from p2e_specs import validate_specs,SPECS
        from run_p2e import schedule
        with frozen_skills("p2e"):
            validate_specs()
        spec=json.loads((SPECS/'experiment.json').read_text(encoding='utf-8'))
        tasks=[t for t in json.loads(Path('benchmarks/p2-hard-v2/tasks.json').read_text(encoding='utf-8')) if t['split']=='development']
        cells=schedule(tasks,spec)
        self.assertEqual(len(cells),144)
        self.assertEqual(len({(c['task_id'],c['condition']['id'],c['repeat']) for c in cells}),144)
        self.assertEqual({(c['condition']['skill_mode'],c['condition']['budget_mode']) for c in cells},
                         {('none','tokens'),('none','economic'),('full','tokens'),('full','economic')})
        self.assertEqual(cells,schedule(tasks,spec))

    def test_independent_budget_input_auditor_catches_forged_remaining_dollars(self):
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
        from audit_p2e import audit_model_inputs
        from score_parts.agent_tools import sha
        from score_parts.context_projection import digest
        class Metered(ReplayController):
            def next_action(inner,history,tools,max_output_tokens):
                inner.last_usage={'tokens_in':100,'tokens_out':10,'cache_read':50,'cache_write':None}
                return super().next_action(history,tools,max_output_tokens)
        f=self.root/'independent'
        r=run(self.source,'P1',f,controller='agent',skill_mode='full',context_mode='history_state',
              adapter=Metered([{'tool':'escalate','arguments':{'reason':'test'}}]),token_budget=64000,
              prices=PRICES,budget_mode='economic',cost_limit_usd=.0048,raw_safety_tokens=64000)
        plan=json.loads((f/'plan.json').read_text(encoding='utf-8'));e=[json.loads(x) for x in (f/'events.jsonl').read_text(encoding='utf-8').splitlines()];t=json.loads((f/'transcript.json').read_text(encoding='utf-8'))
        self.assertTrue(audit_model_inputs(f,plan,r,e,t,inspect_score(self.source))['pass'])
        snap=f/'model-inputs/001.json';payload=json.loads(snap.read_text(encoding='utf-8'));card=next(h['state_card'] for h in payload['history'] if 'state_card' in h)
        card['resources']['cost_budget']['remaining_usd']=1
        snap.write_text(json.dumps(payload),encoding='utf-8');context=next(x for x in e if x['event_type']=='model_context')
        context['snapshot_sha256']=sha(snap);context['state_sha256']=digest(card)
        with self.assertRaisesRegex(ValueError,'resources'):
            audit_model_inputs(f,plan,r,e,t,inspect_score(self.source))


if __name__=='__main__':unittest.main()
