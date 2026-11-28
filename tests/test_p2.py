import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from score_parts.benchmark import generate, execute_matrix, routing_matrix, musical_facts
from score_parts.dataset import freeze_dataset, validate_dataset
from score_parts.agent import ReplayController


class P2Tests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.dataset=self.root/'dataset'
        generate(self.dataset)

    def test_freeze_detects_tampering_before_model_or_output(self):
        frozen=freeze_dataset(self.dataset)
        self.assertTrue(frozen['valid'])
        with self.assertRaisesRegex(ValueError,'already frozen'):
            freeze_dataset(self.dataset)
        path=self.dataset/'routing.json'
        path.write_bytes(path.read_bytes()+b' ')
        factory=unittest.mock.Mock()
        with self.assertRaisesRegex(ValueError,'Frozen file changed'):
            routing_matrix(self.dataset,self.root/'out',adapter_factory=factory)
        factory.assert_not_called()
        self.assertFalse((self.root/'out').exists())

    def test_split_leakage_and_unsafe_paths_rejected(self):
        tasks=json.loads((self.dataset/'tasks.json').read_text(encoding='utf-8'))
        tasks[1]['split']='evaluation'
        (self.dataset/'tasks.json').write_text(json.dumps(tasks),encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'family crosses split'):
            freeze_dataset(self.dataset)
        self.assertFalse((self.dataset/'freeze.json').exists())
        tasks[1]['split']='development'
        tasks[0]['source']='../outside.xml'
        (self.dataset/'tasks.json').write_text(json.dumps(tasks),encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'escapes root'):
            freeze_dataset(self.dataset)

    def test_runtime_drift_is_detected(self):
        freeze_dataset(self.dataset)
        with patch('score_parts.dataset.runtime_identity',return_value={}):
            with self.assertRaisesRegex(ValueError,'runtime changed'):
                validate_dataset(self.dataset)

    def test_routing_subset_usage_cost_trace_and_fresh_conversations(self):
        class Metered(ReplayController):
            model='mock-provider'
            configuration={'model':'mock-provider'}
            def next_action(self,history,tools,max_output_tokens):
                self.last_usage={'tokens_in':100,'tokens_out':20,'cache_read':40,'cache_write':None}
                return super().next_action(history,tools,max_output_tokens)
        result=routing_matrix(self.dataset,self.root/'out',repeats=2,limit=1,variants=['D3'],libraries=['three'],
            prices={'input':1,'cached':.1,'output':2},
            adapter_factory=lambda:Metered([{'tool':'select_skills','arguments':{'names':['score-extract']}}]))
        self.assertEqual(set(result),{'D3-three'})
        self.assertEqual(result['D3-three']['exact'],1)
        self.assertAlmostEqual(result['D3-three']['cost_usd'],.000208)
        traces=[p for p in (self.root/'out').glob('r*.json')]
        self.assertEqual(len(traces),2)
        for trace in traces:
            self.assertEqual(len(json.loads(trace.read_text(encoding='utf-8'))['history']),2)

    def test_routing_over_budget_does_not_load_skills(self):
        class Over(ReplayController):
            model='mock-provider'
            def next_action(self,history,tools,max_output_tokens):
                self.last_usage={'tokens_in':17000,'tokens_out':1,'cache_read':0,'cache_write':None}
                return {'tool':'select_skills','arguments':{'names':['score-extract']}}
        result=routing_matrix(self.dataset,self.root/'out',repeats=1,limit=1,variants=['D1'],libraries=['three'],adapter_factory=lambda:Over([]))
        row=json.loads((self.root/'out/routing-results.jsonl').read_text(encoding='utf-8'))
        self.assertEqual(row['loaded'],[])
        self.assertFalse(row['exact'])
        self.assertEqual(result['D1-three']['errors'],1)

    def test_execution_experiment_records_shared_budget(self):
        with patch('score_parts.benchmark.run',return_value={'status':'escalated','stop_reason':'token_limit'} ) as runner:
            execute_matrix(self.dataset,self.root/'out',arms=['workflow','rules'],repeats=1,limit=1,token_budget=12000,variant='D2')
        self.assertEqual(runner.call_count,2)
        for call in runner.call_args_list:
            self.assertEqual(call.kwargs['token_budget'],12000)
            self.assertEqual(call.kwargs['variant'],'D2')
        config=json.loads((self.root/'out/experiment.json').read_text(encoding='utf-8'))
        self.assertEqual(config['token_budget'],12000)
        self.assertEqual(config['description'],'D2')

    def test_oracle_excludes_full_layout_subtree_but_keeps_music(self):
        from xml.etree import ElementTree as ET
        a=ET.fromstring('<part id="P1"><measure><print><system-layout><system-distance>2</system-distance></system-layout></print><note><pitch><step>C</step></pitch></note></measure></part>')
        b=ET.fromstring('<part id="P1"><measure><note><pitch><step>C</step></pitch></note></measure></part>')
        self.assertEqual(musical_facts(a),musical_facts(b))
        b.find('.//step').text='D'
        self.assertNotEqual(musical_facts(a),musical_facts(b))
