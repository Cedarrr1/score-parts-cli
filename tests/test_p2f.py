import copy,json,sys,tempfile,unittest
from pathlib import Path
from score_parts.agent import run,ReplayController
from score_parts.agent_tools import sha
from score_parts import skill_library
from test_product import MINIMAL
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from calibrate_p2f import predict
from run_p2f import schedule,validate_specs,read


class P2FTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.root=Path(t.name)
        self.source=self.root/'source.musicxml';self.source.write_text(MINIMAL,encoding='utf-8')

    def test_one_bounded_finish_feedback_allows_real_work(self):
        actions=[{'tool':'finish'},{'tool':'extract_part'},{'tool':'render_part','arguments':{'candidate_id':'c000'}},{'tool':'finish'}]
        f=self.root/'validated';r=run(self.source,'P1',f,controller='agent',adapter=ReplayController(actions),finish_policy='validated')
        self.assertTrue(r['geometric_pass']);self.assertEqual(r['finish_rejections'],1);self.assertEqual(r['controller_calls'],4)
        self.assertEqual(r['domain_calls'],2);self.assertEqual(r['stop_reason'],'finished')
        e=[json.loads(x) for x in (f/'events.jsonl').read_text(encoding='utf-8').splitlines()]
        feedback=next(x for x in e if x['event_type']=='finish_rejected')
        self.assertEqual(feedback['observation']['error_code'],'E_TARGET_UNMET');self.assertIsNone(feedback['observation']['candidate_id'])

    def test_second_unresolved_finish_stops_without_free_budget(self):
        r=run(self.source,'P1',self.root/'second',controller='agent',finish_policy='validated',adapter=ReplayController([{'tool':'finish'}]*3))
        self.assertEqual(r['finish_rejections'],2);self.assertEqual(r['stop_reason'],'finish_rejected')
        self.assertEqual(r['controller_calls'],2);self.assertEqual(r['status'],'escalated');self.assertFalse(r['model_initiated_escalation'])

    def test_legacy_finish_behavior_is_explicitly_preserved(self):
        r=run(self.source,'P1',self.root/'legacy',controller='agent',adapter=ReplayController([{'tool':'finish'}]))
        self.assertEqual(r['stop_reason'],'finished');self.assertFalse(r['geometric_pass']);self.assertEqual(r['finish_rejections'],0)

    def test_all_goals_pass_finish_unmodified_and_repeat_patch_still_protected(self):
        initial=[{'tool':'extract_part'},{'tool':'render_part','arguments':{'candidate_id':'c000'}}]
        good=run(self.source,'P1',self.root/'good',controller='agent',finish_policy='validated',adapter=ReplayController(initial+[{'tool':'finish'}]))
        self.assertEqual(good['finish_rejections'],0);self.assertTrue(good['geometric_pass'])
        duplicate=run(self.source,'P1',self.root/'duplicate',controller='agent',finish_policy='validated',adapter=ReplayController(initial+[{'tool':'apply_layout_patch','arguments':{'candidate_id':'c000','scale':70}}]))
        self.assertEqual(duplicate['stop_reason'],'repeated_action')

    def test_system_only_retains_every_document_once_in_system(self):
        observed={}
        class Aware(ReplayController):
            def next_action(inner,history,tools,max_output_tokens):
                observed[inner.placement]=copy.deepcopy((history,tools))
                return {'tool':'escalate','arguments':{'reason':'test'}}
        for placement in ['duplicate','system_only']:
            a=Aware([]);a.placement=placement
            run(self.source,'P1',self.root/placement,controller='agent',skill_mode='full',context_mode='history_state',adapter=a,knowledge_placement=placement)
        history,tools=observed['system_only'];card=next(h['state_card'] for h in history if 'state_card'in h)
        self.assertEqual(history[0],observed['duplicate'][0][0]);self.assertEqual(tools,observed['duplicate'][1])
        for name in skill_library.NAMES:
            self.assertIn(skill_library.body(name),history[0]['system']);self.assertIn(skill_library.reference(name),history[0]['system'])
            self.assertEqual(card['loaded_skills'][name],{'location':'system'});self.assertEqual(card['loaded_references'][name],{'location':'system'})
        self.assertNotIn('load_skill',[x['name'] for x in tools])

    def test_placement_requires_preloaded_full_mode(self):
        with self.assertRaisesRegex(ValueError,'preloaded full'):
            run(self.source,'P1',self.root/'bad',knowledge_placement='system_only')
        self.assertFalse((self.root/'bad').exists())

    def test_offline_cache_prediction_is_bounded_not_a_continuation(self):
        prices={'input':.3,'cached':.006,'output':1.2}
        self.assertAlmostEqual(predict(1000,0,prices),.0006072)
        self.assertAlmostEqual(predict(1000,1,prices),.0003132)
        self.assertEqual(predict(1000,2,prices),predict(1000,1,prices))
        saved=read('docs/p2f-evidence/reservation-calibration.json')
        self.assertEqual(len(saved['frontiers']),47)
        self.assertTrue(all(x['counterfactual_success'] is None and x['next_action'] is None and x['additional_request_count'] is None for x in saved['frontiers']))

    def test_registered_cell_sets_reuse_reference_without_missing_pairs(self):
        validate_specs();spec=read('docs/p2f-specs/experiment.json')
        tasks=[t for t in read('benchmarks/p2-hard-v2/tasks.json') if t['split']=='development']
        for group,n in [('bridge_finish',108),('representation',72)]:
            cells=schedule(tasks,spec['groups'][group]);self.assertEqual(len(cells),n)
            self.assertEqual(len({(c['task_id'],c['condition']['id'],c['repeat']) for c in cells}),n)
            self.assertEqual(cells,schedule(tasks,spec['groups'][group]))

    def test_finish_feedback_cannot_bypass_remaining_token_limit(self):
        class Metered(ReplayController):
            model='metered'
            def next_action(inner,history,tools,max_output_tokens):
                inner.last_usage={'tokens_in':14000,'tokens_out':20,'cache_read':0,'cache_write':None}
                return {'tool':'finish'}
        r=run(self.source,'P1',self.root/'budget',controller='agent',context_mode='history_state',finish_policy='validated',adapter=Metered([]))
        self.assertEqual(r['controller_calls'],1);self.assertEqual(r['finish_rejections'],1)
        self.assertEqual(r['stop_reason'],'token_limit');self.assertEqual(r['domain_calls'],0)

    def test_independent_auditor_reconstructs_corrective_history(self):
        from audit_p2f import audit_model_inputs
        class Metered(ReplayController):
            def next_action(inner,history,tools,max_output_tokens):
                inner.last_usage={'tokens_in':100,'tokens_out':10,'cache_read':0,'cache_write':None}
                return super().next_action(history,tools,max_output_tokens)
        f=self.root/'audit'
        r=run(self.source,'P1',f,controller='agent',context_mode='history_state',finish_policy='validated',
              adapter=Metered([{'tool':'finish'},{'tool':'extract_part'},{'tool':'render_part','arguments':{'candidate_id':'c000'}},{'tool':'finish'}]),
              prices={'input':.3,'cached':.006,'output':1.2},cost_limit_usd=.0048,raw_safety_tokens=64000)
        p=json.loads((f/'plan.json').read_text(encoding='utf-8'));e=[json.loads(x) for x in (f/'events.jsonl').read_text(encoding='utf-8').splitlines()];t=json.loads((f/'transcript.json').read_text(encoding='utf-8'))
        from score_parts.engine import inspect_score
        self.assertTrue(audit_model_inputs(f,p,r,e,t,inspect_score(self.source))['pass'])
        next(x for x in e if x['event_type']=='finish_rejected')['observation']['candidate_id']='fake'
        with self.assertRaises(ValueError):audit_model_inputs(f,p,r,e,t,inspect_score(self.source))

    def test_product_and_benchmark_entry_defaults_are_distinct(self):
        from score_parts.budget_policy import resolve_entry_profile
        self.assertEqual(resolve_entry_profile('benchmark'),{'budget_mode':'tokens','token_budget':16000})
        self.assertEqual(resolve_entry_profile('product'),{'budget_mode':'economic','token_budget':64000})
        self.assertEqual(resolve_entry_profile('product','tokens',24000),{'budget_mode':'tokens','token_budget':24000})
        with self.assertRaisesRegex(ValueError,'requires prices'):
            run(self.source,'P1',self.root/'no-money',controller='agent',adapter=ReplayController([]),**resolve_entry_profile('product'))
        self.assertFalse((self.root/'no-money').exists())


if __name__=='__main__':unittest.main()
