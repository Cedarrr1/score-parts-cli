import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from score_parts.agent import run, ReplayController
from score_parts.agent_tools import write_json
from score_parts.engine import inspect_score
from score_parts import skill_library
from test_product import MINIMAL
from frozen_skills import frozen_skills
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from cost_ledger import decompose, byte_size, collect_run
from audit_p2d import audit_model_inputs
from p2d_specs import SPECS, validate_specs
from run_p2d import schedule, register, validate_registration, execute


class P2DTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / 'source.musicxml'; self.source.write_text(MINIMAL, encoding='utf-8')

    def test_bytes_add_up_with_unicode_escaping_and_loaded_documents(self):
        payload = {'tools': [{'name': 'x', 'description': '非 ASCII'}], 'history': [
            {'system': 'common\nscore-extract: quoted "text"\n第二行'}, {'task': {'part_id': 'P1'}},
            {'action': {'tool': 'load_skill'}, 'observation': {'text': 'rules\\path\n音乐'}},
            {'state_card': {'loaded_skills': {'x': 'body'}, 'loaded_references': {'x': 'ref'}, 'candidates': []}}]}
        d = decompose(payload)
        self.assertEqual(sum(d['components_bytes'].values()), d['payload_bytes'])
        self.assertEqual(d['payload_bytes'], byte_size(payload['history']) + len(json.dumps(payload['tools']).encode()))
        self.assertGreater(d['components_bytes']['skill_documents'], 20)
        self.assertGreaterEqual(d['components_bytes']['serialization_structure'], 0)

    def test_same_tools_full_has_initial_knowledge_progressive_does_not(self):
        inputs = {}
        class Aware(ReplayController):
            def next_action(inner, history, tools, max_output_tokens):
                inputs[inner.mode] = copy.deepcopy({'history': history, 'tools': tools})
                inner.last_usage = {'tokens_in': 0, 'tokens_out': 0, 'cache_read': 0, 'cache_write': None}
                return super().next_action(history, tools, max_output_tokens)
        for mode in ('full', 'progressive'):
            adapter = Aware([{'tool': 'escalate', 'arguments': {'reason': 'test'}}]); adapter.mode = mode
            folder = self.root / mode
            receipt = run(self.source, 'P1', folder, controller='agent', adapter=adapter,
                          skill_mode=mode, context_mode='history_state', variant='D2', tool_visibility='legacy')
            plan=json.loads((folder/'plan.json').read_text(encoding='utf-8'))
            events=[json.loads(x) for x in (folder/'events.jsonl').read_text(encoding='utf-8').splitlines()]
            transcript=json.loads((folder/'transcript.json').read_text(encoding='utf-8'))
            self.assertTrue(audit_model_inputs(folder,plan,receipt,events,transcript,inspect_score(self.source))['pass'])
            card = next(h['state_card'] for h in inputs[mode]['history'] if 'state_card' in h)
            self.assertEqual(set(card['loaded_skills']), set(skill_library.NAMES) if mode == 'full' else set())
            self.assertEqual(set(card['loaded_references']), set(skill_library.NAMES) if mode == 'full' else set())
            for name in skill_library.NAMES:
                if mode == 'full':
                    self.assertEqual(card['loaded_skills'][name],skill_library.body(name))
                    self.assertEqual(card['loaded_references'][name],skill_library.reference(name))
                else:
                    self.assertNotIn(skill_library.body(name),inputs[mode]['history'][0]['system'])
        self.assertEqual(inputs['full']['tools'], inputs['progressive']['tools'])
        self.assertEqual(len(inputs['full']['tools']),10)

    def test_full_uses_existing_strict_repeat_rule(self):
        action={'tool':'load_skill','arguments':{'name':'score-extract'}}
        receipt=run(self.source,'P1',self.root/'repeat',controller='agent',skill_mode='full',
                    context_mode='history_state',adapter=ReplayController([action]), tool_visibility='legacy')
        self.assertEqual(receipt['stop_reason'],'repeated_action')
        self.assertEqual(receipt['load_acknowledgments'],0)

    def test_frozen_skill_tampering_is_detected(self):
        with frozen_skills("p2d") as root:
            validate_specs()
            (root / "score-extract/SKILL.md").write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "Frozen skill content changed"):
                validate_specs()

    @frozen_skills("p2d")
    def test_registered_schedule_has_72_cells_only_development(self):
        validate_specs()
        spec=json.loads((SPECS/'experiment.json').read_text(encoding='utf-8'))
        tasks=[t for t in json.loads(Path('benchmarks/p2-hard-v2/tasks.json').read_text(encoding='utf-8')) if t['split']=='development']
        cells=schedule(tasks,spec)
        self.assertEqual(cells,schedule(tasks,spec))
        self.assertEqual(len(cells),72)
        self.assertEqual(len({(c['task_id'],c['condition']['id'],c['repeat']) for c in cells}),72)
        self.assertEqual({c['condition']['skill_mode'] for c in cells},{'full','progressive'})

    @frozen_skills("p2d")
    def test_registration_spec_tampering_cannot_relabel_an_experiment(self):
        output=self.root/'registered';register(output)
        path=output/'registration.json';reg=json.loads(path.read_text(encoding='utf-8'))
        validate_registration(path)
        reg['spec']['description']='D1';write_json(path,reg)
        with self.assertRaisesRegex(ValueError,'differs from frozen'):
            validate_registration(path)

    @frozen_skills("p2d")
    def test_model_configuration_drift_rejected_before_started_marker(self):
        output=self.root/'registered';register(output)
        with patch('run_p2d.APIController') as adapter:
            adapter.return_value.configuration={'model':'wrong'}
            with self.assertRaisesRegex(ValueError,'Model configuration differs'):
                execute(output/'registration.json',1)
        self.assertFalse((output/'started.json').exists())

    def test_cost_ledger_rejects_usage_mismatch(self):
        class Metered(ReplayController):
            def next_action(inner,history,tools,max_output_tokens):
                inner.last_usage={'tokens_in':0,'tokens_out':0,'cache_read':0,'cache_write':None}
                return super().next_action(history,tools,max_output_tokens)
        f=self.root/'usage'
        run(self.source,'P1',f,controller='agent',context_mode='history_state',adapter=Metered([{'tool':'finish'}]))
        result={'arm':'none','task_id':'test','repeat':0,'stratum':'initially_satisfied','R':1}
        write_json(f/'diagnostic-result.json',result)
        records,_=collect_run(f,result);self.assertEqual(len(records),1)
        receipt=json.loads((f/'receipt.json').read_text(encoding='utf-8'));receipt['usage']['tokens_in']=1;write_json(f/'receipt.json',receipt)
        with self.assertRaisesRegex(ValueError,'Provider usage totals mismatch'):
            collect_run(f,result)


if __name__=='__main__':unittest.main()
