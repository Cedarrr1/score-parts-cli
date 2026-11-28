import importlib.util
import hashlib
import copy
from pathlib import Path
import unittest

spec=importlib.util.spec_from_file_location('p2b_analysis',Path(__file__).resolve().parents[1]/'tools/analyze_p2b.py')
analysis=importlib.util.module_from_spec(spec);spec.loader.exec_module(analysis)


class P2BAnalysisTests(unittest.TestCase):
    def test_same_row_count_cannot_hide_missing_or_extra_cells(self):
        expected={('t1','a',0),('t1','a',1),('t2','a',0),('t2','a',1)}
        observations=[{'task_id':task,'arm':arm,'repeat':repeat} for task,arm,repeat in expected]
        analysis.require_matrix(observations,expected,('task_id','arm','repeat'))
        observations[0]['repeat']=99
        with self.assertRaisesRegex(ValueError,'coverage mismatch'):
            analysis.require_matrix(observations,expected,('task_id','arm','repeat'))

    def test_duplicate_cells_are_not_independent_repeats(self):
        observation={'task_id':'t1','arm':'a','repeat':0}
        with self.assertRaisesRegex(ValueError,'Duplicate'):
            analysis.require_matrix([observation,observation],{('t1','a',0),('t1','a',1)},('task_id','arm','repeat'))

    def contract_fixture(self):
        task={'id':'t','source_sha256':'source-hash','part_id':'P1','max_pages':2,
              'initial_layout':{'scale':70,'margin_mm':12}}
        observation={'arm':'agent-progressive-ack','repeat':0}
        limits={'domain_calls':12,'modifications':3,'tokens':16000,'controller_steps':21}
        configuration={'model':'registered'}
        plan={'task_id':'t','repeat':0,'controller':'agent','skills':'progressive','description_variant':'D2',
              'source_sha256':'source-hash','part_id':'P1','max_pages':2,'initial_layout':task['initial_layout'],
              'load_policy':'idempotent','limits':limits,'model_configuration':configuration,
              'system_sha256':hashlib.sha256(b'fixed prompt').hexdigest()}
        receipt={'domain_calls':0,'controller_calls':1,'usage_complete':True,
                 'usage':{'tokens_in':10,'tokens_out':2},'load_acknowledgments':0,'stop_reason':'finished'}
        events=[{'event_type':'model_usage','tokens_in':10,'tokens_out':2}]
        return task,observation,plan,receipt,events,{'runtime':{'limits':limits}}, {'model_configuration':configuration},[{'system':'fixed prompt'}]

    def test_success_counts_cannot_hide_changed_initial_layout_or_policy(self):
        arguments=list(self.contract_fixture())
        self.assertTrue(analysis.audit_run_contract(*arguments)['contract_pass'])
        arguments[2]=copy.deepcopy(arguments[2]);arguments[2]['initial_layout']['scale']=60
        with self.assertRaisesRegex(ValueError,'initial_layout'):
            analysis.audit_run_contract(*arguments)
        arguments=list(self.contract_fixture());arguments[2]['load_policy']='strict'
        with self.assertRaisesRegex(ValueError,'load_policy'):
            analysis.audit_run_contract(*arguments)

    def test_usage_totals_and_post_overrun_tool_execution_are_audited(self):
        arguments=list(self.contract_fixture());arguments[3]['usage']['tokens_in']=11
        with self.assertRaisesRegex(ValueError,'Token usage accounting'):
            analysis.audit_run_contract(*arguments)
        arguments=list(self.contract_fixture())
        arguments[3].update(domain_calls=1,stop_reason='token_limit',usage={'tokens_in':16001,'tokens_out':2})
        arguments[4][0]['tokens_in']=16001
        arguments[4].append({'event_type':'tool_result','tool_name':'extract_part','tool_ok':True,'arguments':{}})
        with self.assertRaisesRegex(ValueError,'after token overrun'):
            analysis.audit_run_contract(*arguments)

    def test_document_reload_cannot_be_reported_as_a_single_ack(self):
        arguments=list(self.contract_fixture())
        arguments[4].extend([{'event_type':'skill_loaded','skill_name':'score-extract'}]*2)
        with self.assertRaisesRegex(ValueError,'more than once'):
            analysis.audit_run_contract(*arguments)
