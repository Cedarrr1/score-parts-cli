import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree as ET
from reportlab.pdfgen import canvas

from score_parts.agent import run, ReplayController
from score_parts.agent_tools import sha, write_json
from score_parts.benchmark import oracle, musical_facts, routing_matrix, generate
from score_parts.dataset import freeze_dataset, validate_dataset, runtime_identity
from score_parts.engine import _single_part, _read_musicxml
from score_parts.evaluation import calibration_evidence
from test_product import MINIMAL


class HardEvaluationTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.source=self.root/'source.musicxml'; self.source.write_text(MINIMAL,encoding='utf-8')

    def fixture(self):
        xml=self.root/'part.musicxml'; xml.write_bytes(_single_part(_read_musicxml(self.source),'P1'))
        pdf=self.root/'part.pdf'
        p=canvas.Canvas(str(pdf),pagesize=(595.276,841.890))
        for _ in range(2): p.drawString(100,600,'Notation fixture'); p.showPage()
        p.save()
        task={'id':'test','family':'f1','source':self.source.name,'source_sha256':sha(self.source),'part_id':'P1',
              'max_pages':1,'expected':'escalate','musical_facts':musical_facts(_read_musicxml(xml).find('part'))}
        receipt={'status':'escalated','stop_reason':'escalated','hard_pass':True,'selected_candidate':'c000',
            'artifacts':{k:{'path':f.name,'sha256':sha(f)} for k,f in [('xml',xml),('pdf',pdf)]}}
        return task,receipt,xml,pdf

    def test_escalation_reads_files_instead_of_claimed_pass(self):
        task,receipt,xml,pdf=self.fixture()
        self.assertTrue(oracle(task,self.root,receipt,self.root))
        xml.write_text(xml.read_text(encoding='utf-8').replace('<step>C</step>','<step>D</step>'),encoding='utf-8')
        receipt['artifacts']['xml']['sha256']=sha(xml)
        self.assertFalse(oracle(task,self.root,receipt,self.root))

    def test_metadata_and_pdf_mutation_cannot_pass_escalation(self):
        task,receipt,xml,pdf=self.fixture()
        original=xml.read_bytes()
        root=ET.parse(xml).getroot(); root.find('./part-list/score-part/part-name').text='Wrong instrument'
        ET.ElementTree(root).write(xml,encoding='utf-8')
        receipt['artifacts']['xml']['sha256']=sha(xml)
        self.assertFalse(oracle(task,self.root,receipt,self.root))
        xml.write_bytes(original); receipt['artifacts']['xml']['sha256']=sha(xml)
        pdf.write_bytes(b'not a PDF'); receipt['artifacts']['pdf']['sha256']=sha(pdf)
        self.assertFalse(oracle(task,self.root,receipt,self.root))

    def test_budget_stop_never_counts_as_model_infeasibility(self):
        task,receipt,_,_=self.fixture()
        for stop in ('token_limit','action_limit','no_progress','repeated_action','controller_error'):
            receipt['stop_reason']=stop
            self.assertFalse(oracle(task,self.root,receipt,self.root))

    def test_exhaustive_grid_rejects_missing_states_and_false_infeasible_label(self):
        task,receipt,_,_=self.fixture()
        task['calibration']='grid.json'
        rows=[{'scale':s,'margin_mm':m,'pages':2,'hard_pass':True,'independent_content_pass':True}
              for s in (70,65,60) for m in (12,15,18)]
        grid={'source_sha256':task['source_sha256'],'part_id':'P1','layouts':rows}
        write_json(self.root/'grid.json',grid)
        self.assertTrue(oracle(task,self.root,receipt,self.root))
        grid['layouts'][0]['pages']=1; write_json(self.root/'grid.json',grid)
        self.assertFalse(oracle(task,self.root,receipt,self.root))
        grid['layouts'].pop(); write_json(self.root/'grid.json',grid)
        with self.assertRaisesRegex(ValueError,'Incomplete'): calibration_evidence(task,self.root)

    def test_one_idempotent_ack_recovers_without_reloading_documents(self):
        actions=[{'tool':'load_skill','arguments':{'name':'score-extract'}},
                 {'tool':'load_skill','arguments':{'name':'score-extract'}},
                 {'tool':'extract_part'}, {'tool':'render_part','arguments':{'candidate_id':'c000'}}, {'tool':'finish'}]
        strict=run(self.source,'P1',self.root/'strict',controller='agent',skill_mode='progressive',adapter=ReplayController(actions))
        recovered=run(self.source,'P1',self.root/'ack',controller='agent',skill_mode='progressive',adapter=ReplayController(actions),load_policy='idempotent')
        self.assertFalse(strict['hard_pass'])
        self.assertEqual(strict['stop_reason'],'repeated_action')
        self.assertTrue(recovered['hard_pass'])
        self.assertEqual(recovered['load_acknowledgments'],1)
        events=[json.loads(x) for x in (self.root/'ack/events.jsonl').read_text(encoding='utf-8').splitlines()]
        self.assertEqual(sum(x['event_type']=='skill_loaded' for x in events),1)
        self.assertEqual(sum(x['event_type']=='load_acknowledged' for x in events),1)

    def test_third_load_still_stops_and_budget_guard_precedes_ack(self):
        action={'tool':'load_skill','arguments':{'name':'score-extract'}}
        receipt=run(self.source,'P1',self.root/'triple',controller='agent',skill_mode='progressive',adapter=ReplayController([action]*3),load_policy='idempotent')
        self.assertEqual(receipt['stop_reason'],'repeated_action')
        self.assertEqual(receipt['controller_calls'],3)
        class Metered(ReplayController):
            model='metered'
            def next_action(self,history,tools,max_output_tokens):
                self.last_usage={'tokens_in':100 if len(history)==2 else 20000,'tokens_out':10,'cache_read':0,'cache_write':None}
                return super().next_action(history,tools,max_output_tokens)
        receipt=run(self.source,'P1',self.root/'budget',controller='agent',skill_mode='progressive',adapter=Metered([action]*2),load_policy='idempotent')
        self.assertEqual(receipt['stop_reason'],'token_limit')
        self.assertEqual(receipt['load_acknowledgments'],0)

    def test_environment_versions_are_enforced(self):
        dataset=self.root/'data'; generate(dataset); freeze_dataset(dataset)
        identity=runtime_identity(); identity['environment']['packages']['verovio']='changed'
        with patch('score_parts.dataset.runtime_identity',return_value=identity):
            with self.assertRaisesRegex(ValueError,'runtime changed'): validate_dataset(dataset)
        self.assertTrue(validate_dataset(dataset,check_runtime=False)['valid'])

    def test_scope_prompt_is_only_changed_factor(self):
        dataset=self.root/'data'; generate(dataset)
        factory=lambda:ReplayController([{'tool':'select_skills','arguments':{'names':[]}}])
        for policy in ('legacy','scope'):
            routing_matrix(dataset,self.root/policy,variants=['D2'],libraries=['three'],repeats=1,limit=1,adapter_factory=factory,routing_policy=policy)
        paths=[next(p for p in (self.root/policy).glob('r*.json')) for policy in ('legacy','scope')]
        a,b=[json.loads(p.read_text(encoding='utf-8')) for p in paths]
        self.assertEqual(a['tool'],b['tool']); self.assertEqual(a['history'][1],b['history'][1])
        self.assertTrue(b['history'][0]['system'].endswith(a['history'][0]['system']))
        self.assertIn('unsupported',b['history'][0]['system'])

    def test_registered_model_mismatch_fails_before_output(self):
        from score_parts.dataset import validate_model_configuration
        dataset=self.root/'data'; generate(dataset)
        write_json(dataset/'protocol.json',{'model_configuration':{'model':'registered'}})
        with self.assertRaisesRegex(ValueError,'configuration differs'):
            validate_model_configuration(dataset,{'model':'other'})
        with self.assertRaisesRegex(ValueError,'configuration differs'):
            routing_matrix(dataset,self.root/'not-created',repeats=1,limit=1,
                           adapter_factory=lambda:ReplayController([]))
        self.assertFalse((self.root/'not-created').exists())

    def test_difficulty_summary_keeps_infeasible_and_repair_separate(self):
        from score_parts.benchmark import summarize
        rows=[]
        for difficulty,success in [('page_reduction',True),('bounded_infeasible',False)]:
            for repeat in range(3):
                rows.append({'arm':'a','task_id':difficulty,'family':'f1','difficulty':difficulty,
                             'success':success,'repeat':repeat,'page_regret':1,
                             'termination_kind':'budget_stop' if not success else 'completed'})
        result=summarize(rows,bootstrap_samples=10)
        self.assertEqual(result['arms']['a']['pass@1'],.5)
        self.assertEqual(result['by_difficulty']['page_reduction']['a']['pass^3'],1)
        self.assertEqual(result['by_difficulty']['bounded_infeasible']['a']['pass^3'],0)
        self.assertEqual(result['by_difficulty']['bounded_infeasible']['a']['budget_stops'],3)

    def test_reference_ack_is_bounded_and_requires_loaded_skill(self):
        actions=[{'tool':'load_skill','arguments':{'name':'qa-triage'}},
                 {'tool':'load_reference','arguments':{'name':'qa-triage'}},
                 {'tool':'load_reference','arguments':{'name':'qa-triage'}},
                 {'tool':'load_reference','arguments':{'name':'qa-triage'}}]
        receipt=run(self.source,'P1',self.root/'refs',controller='agent',skill_mode='progressive',
                    adapter=ReplayController(actions),load_policy='idempotent')
        self.assertEqual(receipt['stop_reason'],'repeated_action')
        self.assertEqual(receipt['load_acknowledgments'],1)
        self.assertEqual(receipt['controller_calls'],4)
