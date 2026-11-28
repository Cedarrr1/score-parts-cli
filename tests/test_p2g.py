import copy,json,tempfile,unittest,sys
from pathlib import Path
from unittest.mock import patch
from score_parts.agent import run, ReplayController
from score_parts.repair import classify_failure,initial_actor,run_repair,rule_action,system_prompt
from score_parts.agent_tools import Workbench,write_json
from score_parts import skill_library
from test_product import MINIMAL

class Metered(ReplayController):
    model='test-metered'
    def __init__(self,actions,usage=None):
        super().__init__(actions);self.inputs=[];self.meter=usage or {'tokens_in':100,'tokens_out':10,'cache_read':0,'cache_write':None}
    def next_action(self,history,tools,max_output_tokens):
        self.inputs.append(copy.deepcopy(history));self.last_usage=dict(self.meter)
        return super().next_action(history,tools,max_output_tokens)

class RepairTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)
        self.source=self.root/'source.musicxml';self.source.write_text(MINIMAL,encoding='utf-8')
    def read(self,folder):
        return [json.loads(s) for s in (self.root/folder/'events.jsonl').read_text(encoding='utf-8').splitlines()]
    def execute(self,folder='run',**kwargs):return run(self.source,'P1',self.root/folder,controller='repair',**kwargs)
    def simulation(self,codes):
        original=Workbench.call
        def call(wb,name,args=None):
            result=original(wb,name,args)
            for record in result.get('artifacts',[]):
                v=record.get('verification')
                if v is not None:
                    v['findings']=[{'code':c,'severity':'warning'} for c in codes(record['layout'])]
                    v['metrics']['page_excess']=int('E_PAGE_LIMIT' in [x['code'] for x in v['findings']])
            return result
        return patch.object(Workbench,'call',call)
    def test_signature_priority_and_coverage(self):
        v={'hard_pass':True,'coverage':{'pdf_geometry':'checked'},'findings':[]}
        for codes,expected in [([], 'satisfied'),(['page_turn_review'],'satisfied'),(['E_PAGE_LIMIT'],'page_only'),(['sparse_last_page'],'geometry_only'),(['E_PAGE_LIMIT','tight_margin'],'mixed'),(['missing_title'],'unsupported')]:
            self.assertEqual(classify_failure({**v,'findings':[{'code':c} for c in codes]}),expected)
        self.assertEqual(classify_failure({**v,'hard_pass':False}),'verification_failed')
        self.assertEqual(classify_failure({**v,'execution_error':True}),'verification_failed')
        self.assertEqual(classify_failure({**v,'coverage':{}}),'verification_failed')
        self.assertEqual(classify_failure(None),'verification_failed')
    def test_dispatch_uses_only_evidence(self):
        for sig,actor in [('page_only','rules'),('geometry_only','model'),('mixed','model'),('satisfied','runtime'),('unsupported','runtime')]:self.assertEqual(initial_actor('routed',sig),actor)
        for label in ['expected','difficulty','calibration']:
            a={'hard_pass':True,'coverage':{'pdf_geometry':'checked'},'findings':[{'code':'E_PAGE_LIMIT'}]}
            self.assertEqual(classify_failure({**a,label:'wrong'}),classify_failure(a))
    def test_satisfied_all_strategies_zero_requests(self):
        for strategy in ['rules','routed','model','rule_once_then_model']:
            with patch('score_parts.model_adapter.APIController',side_effect=AssertionError('must not construct client')):
                r=self.execute(strategy,repair_strategy=strategy)
            self.assertEqual(r['stop_reason'],'verified_complete');self.assertEqual(r['controller_calls'],0)
            self.assertEqual(r['domain_calls'],2);self.assertEqual(r['completion_actor'],'runtime');self.assertFalse(r['model_initiated_escalation'])
    def test_page_rule_and_common_bootstrap(self):
        with self.simulation(lambda l:['E_PAGE_LIMIT'] if l['scale']==70 else []):r=self.execute(repair_strategy='routed')
        self.assertEqual(r['stop_reason'],'verified_complete');self.assertEqual(r['domain_calls'],3);self.assertEqual(r['controller_calls'],0)
        self.assertEqual(r['repair_decisions'],1);self.assertEqual(r['initial_signature'],'page_only')
    def test_mixed_goes_model_and_no_skill_context(self):
        a=Metered([{'tool':'apply_layout_patch','arguments':{'candidate_id':'c000','scale':65,'margin_mm':12}}])
        with self.simulation(lambda l:['E_PAGE_LIMIT','sparse_last_page'] if l['scale']==70 else []):r=self.execute(adapter=a)
        self.assertEqual(r['initial_signature'],'mixed');self.assertEqual(r['controller_calls'],1);self.assertTrue(r['geometric_pass'])
        card=a.inputs[0][-1]['state_card'];self.assertEqual(card['loaded_skills'],{});self.assertEqual(card['resources']['remaining_domain_calls'],10)
        self.assertEqual(card['resources']['remaining_controller_requests'],21)
    def test_handoff_keeps_attempts_resources_and_protection(self):
        a=Metered([{'tool':'apply_layout_patch','arguments':{'candidate_id':'c001','scale':60,'margin_mm':12}}])
        with self.simulation(lambda l:['sparse_last_page'] if l['scale']!=60 else []):r=self.execute(repair_strategy='rule_once_then_model',adapter=a)
        card=a.inputs[0][-1]['state_card'];self.assertEqual(card['resources']['remaining_modifications'],2)
        self.assertEqual(card['resources']['remaining_controller_requests'],20);self.assertEqual(card['guards']['no_progress'],1)
        self.assertEqual(len(card['attempted_layouts']),2);self.assertEqual(r['domain_calls'],4);self.assertEqual(r['repair_decisions'],2)
        self.assertEqual(sum(e['event_type']=='handoff' for e in self.read('run')),1)
    def test_repeated_patch_stops_and_no_progress_survives_handoff(self):
        a=Metered([{'tool':'apply_layout_patch','arguments':{'candidate_id':'c001','scale':65,'margin_mm':12}}])
        with self.simulation(lambda l:['sparse_last_page']):r=self.execute(repair_strategy='rule_once_then_model',adapter=a)
        self.assertEqual(r['stop_reason'],'repeated_action');self.assertEqual(len(list((self.root/'run/candidates').iterdir())),2)
    def test_unimproved_second_patch_stops_with_original_guard(self):
        a=Metered([{'tool':'apply_layout_patch','arguments':{'candidate_id':'c001','scale':60,'margin_mm':12}}])
        with self.simulation(lambda l:['sparse_last_page']):r=self.execute(repair_strategy='rule_once_then_model',adapter=a)
        self.assertEqual(r['stop_reason'],'no_progress');self.assertEqual(r['no_progress'],2);self.assertEqual(r['controller_calls'],1)
    def test_unknown_findings_stop_without_model(self):
        with self.simulation(lambda l:['missing_title']):r=self.execute()
        self.assertEqual(r['stop_reason'],'unsupported_findings');self.assertEqual(r['controller_calls'],0)
    def test_finish_feedback_bounded(self):
        a=Metered([{'tool':'finish'}]*3)
        with self.simulation(lambda l:['sparse_last_page']):r=self.execute(adapter=a)
        self.assertEqual(r['stop_reason'],'finish_rejected');self.assertEqual(r['finish_rejections'],2);self.assertEqual(r['controller_calls'],2)
    def test_actual_overrun_cannot_execute_action(self):
        a=Metered([{'tool':'apply_layout_patch','arguments':{'candidate_id':'c000','scale':65,'margin_mm':12}}],usage={'tokens_in':16001,'tokens_out':10,'cache_read':0,'cache_write':None})
        with self.simulation(lambda l:['sparse_last_page']):r=self.execute(adapter=a)
        self.assertEqual(r['stop_reason'],'token_limit');self.assertEqual(r['domain_calls'],2)
    def test_missing_usage_fails_closed(self):
        a=ReplayController([{'tool':'escalate','arguments':{'reason':'unknown'}}])
        with self.simulation(lambda l:['sparse_last_page']):r=self.execute(adapter=a)
        self.assertEqual(r['stop_reason'],'controller_error');self.assertFalse(r['usage_complete']);self.assertEqual(r['domain_calls'],2)
    def test_skills_rejected_before_directory_creation_and_prompt_preserved(self):
        with self.assertRaises(ValueError):self.execute(skill_mode='full')
        self.assertFalse((self.root/'run').exists())
        a=Metered([{'tool':'finish'}]);run(self.source,'P1',self.root/'old',controller='agent',adapter=a)
        self.assertEqual(a.inputs[0][0]['system'],system_prompt('P1'))
    def test_real_source_tamper_rejected(self):
        a=Metered([{'tool':'inspect_score'}]);old=a.next_action
        def tamper(*args):
            act=old(*args);self.source.write_text(MINIMAL+'\n',encoding='utf-8');return act
        a.next_action=tamper
        with self.simulation(lambda l:['sparse_last_page']):r=self.execute(adapter=a)
        self.assertEqual(r['stop_reason'],'verification_failed');self.assertFalse(r['hard_pass'])

    def test_independent_audit_detects_forged_route_and_counter(self):
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
        from audit_p2g import audit_run
        r=self.execute(repair_strategy='routed');folder=self.root/'run'
        self.assertTrue(audit_run(folder)['pass'])
        events=self.read('run');next(e for e in events if e['event_type']=='dispatch')['actor']='model'
        (folder/'events.jsonl').write_text(''.join(json.dumps(e)+'\n' for e in events),encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'dispatch'):audit_run(folder)
    def test_model_audit_rebuilds_finish_feedback_and_state(self):
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
        from audit_p2g import audit_run
        a=Metered([{'tool':'finish','arguments':{}},{'tool':'escalate','arguments':{'reason':'bounded attempt'}}])
        with self.simulation(lambda l:['sparse_last_page']):
            self.execute(adapter=a)
            self.assertTrue(audit_run(self.root/'run',fresh=False)['pass'])
            p=self.root/'run/model-inputs/002.json';payload=json.loads(p.read_text(encoding='utf-8'))
            payload['history'][-1]['state_card']['resources']['remaining_modifications']=99
            write_json(p,payload)
            with self.assertRaises(ValueError):audit_run(self.root/'run',fresh=False)
    def test_shared_three_modification_limit_and_exhaustion_wording(self):
        a=Metered([{'tool':'apply_layout_patch','arguments':{'candidate_id':'c000','scale':65,'margin_mm':12}},
                   {'tool':'apply_layout_patch','arguments':{'candidate_id':'c001','scale':70,'margin_mm':15}},
                   {'tool':'apply_layout_patch','arguments':{'candidate_id':'c002','scale':60,'margin_mm':12}}])
        # Improvement of finding count on each step prevents no_progress masking the modification guard.
        codes={(70,12):['edge_ink','tight_margin','sparse_last_page','E_PAGE_LIMIT'],(65,12):['tight_margin','sparse_last_page','E_PAGE_LIMIT'],(70,15):['sparse_last_page','E_PAGE_LIMIT'],(60,12):['E_PAGE_LIMIT']}
        with self.simulation(lambda l:codes[(l['scale'],l['margin_mm'])]):r=self.execute(repair_strategy='model',adapter=a)
        self.assertEqual(r['stop_reason'],'action_limit');self.assertEqual(r['termination_detail'],'modification_limit')
        self.assertEqual(r['controller_calls'],3);self.assertEqual(r['domain_calls'],5)

if __name__=='__main__':unittest.main()
