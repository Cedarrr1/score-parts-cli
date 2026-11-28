import copy
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from score_parts.agent import run, ReplayController
from score_parts.agent_tools import Workbench, sha
from score_parts import context_projection as projection
from score_parts.agent import compact, best_candidate
from score_parts.diagnostics import run_metrics, quantiles
from test_product import MINIMAL

ROOT = Path(__file__).resolve().parents[1]
import sys
sys.path.insert(0, str(ROOT / 'tools'))
from analyze_p2c import validate_specs
from run_p2c import schedule
from summarize_p2c import audit_model_inputs
from score_parts.engine import inspect_score


class ProjectionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / 'source.musicxml'
        self.source.write_text(MINIMAL, encoding='utf-8')

    def read_run(self, folder):
        return [json.loads((folder / name).read_text(encoding='utf-8')) if not name.endswith('jsonl') else
                [json.loads(x) for x in (folder / name).read_text(encoding='utf-8').splitlines()]
                for name in ('plan.json', 'receipt.json', 'events.jsonl', 'transcript.json')]

    def test_empty_state_is_valid_and_tampered_state_rejected(self):
        bench = Workbench(self.source, 'P1', self.root / 'bench')
        state = dict(workbench=bench, task={'part_id': 'P1', 'max_pages': 1, 'initial_layout': {'scale': 70, 'margin_mm': 12}},
                     loaded=set(), references=set(), usage={'tokens_in': 0, 'tokens_out': 0}, api_calls=0,
                     domain_calls=0, no_progress=0, load_policy='strict', load_acks=set(), seen=set(),
                     limits={'controller_steps': 21, 'domain_calls': 12, 'modifications': 3, 'tokens': 16000},
                     compact=compact, best=None)
        card = projection.make_state_card(**state)
        projection.validate_card(card, **state)
        self.assertEqual(card['loaded_skills'], {})
        self.assertEqual(card['attempted_layouts'], [])
        card['resources']['remaining_tokens'] = 15999
        with self.assertRaisesRegex(ValueError, 'differs'):
            projection.validate_card(card, **state)

    def test_loaded_knowledge_candidates_and_guards_survive_projection(self):
        actions = [{'tool': 'load_skill', 'arguments': {'name': 'layout-repair'}},
                   {'tool': 'load_reference', 'arguments': {'name': 'layout-repair'}},
                   {'tool': 'extract_part'}, {'tool': 'render_part', 'arguments': {'candidate_id': 'c000'}},
                   {'tool': 'apply_layout_patch', 'arguments': {'candidate_id': 'c000', 'scale': 65, 'margin_mm': 12}},
                   {'tool': 'finish'}]
        class Aware(ReplayController):
            def next_action(inner, history, tools, max_output_tokens):
                card = next(h['state_card'] for h in history if 'state_card' in h)
                index = 21 - card['resources']['remaining_controller_requests']
                if index >= 2:
                    self.assertIn('layout-repair', card['loaded_skills'])
                    self.assertIn('layout-repair', card['loaded_references'])
                    self.assertIn('At most three modifications', card['loaded_references']['layout-repair'])
                if index == 5:
                    self.assertEqual(len(card['candidates']), 2)
                    self.assertEqual(len(card['attempted_layouts']), 2)
                    self.assertEqual(card['resources']['remaining_modifications'], 2)
                    self.assertEqual(card['guards']['no_progress'], 1)
                inner.last_usage = {'tokens_in': 0, 'tokens_out': 0, 'cache_read': 0, 'cache_write': None}
                return super().next_action(history, tools, max_output_tokens)
        for mode in ('history_state', 'projection_state'):
            folder = self.root / mode
            receipt = run(self.source, 'P1', folder, controller='agent', skill_mode='progressive',
                          adapter=Aware(actions), context_mode=mode)
            self.assertEqual(receipt['stop_reason'], 'finished')
            plan, receipt, events, transcript = self.read_run(folder)
            self.assertTrue(audit_model_inputs(folder, plan, receipt, events, transcript, inspect_score(self.source))['pass'])
            snapshots = [json.loads(p.read_text(encoding='utf-8')) for p in sorted((folder / 'model-inputs').glob('*.json'))]
            if mode == 'projection_state':
                self.assertLessEqual(max(len(p['history']) for p in snapshots), 4)
            # Independent audit catches actual missing input, beyond hash consistency alone.
            path = folder / 'model-inputs/006.json'
            payload = json.loads(path.read_text(encoding='utf-8'))
            card = next(h['state_card'] for h in payload['history'] if 'state_card' in h)
            card['attempted_layouts'] = []
            path.write_text(json.dumps(payload), encoding='utf-8')
            context = [e for e in events if e['event_type'] == 'model_context'][-1]
            context['snapshot_sha256'] = sha(path)
            context['state_sha256'] = projection.digest(card)
            with self.assertRaisesRegex(ValueError, 'Attempted layouts'):
                audit_model_inputs(folder, plan, receipt, events, transcript, inspect_score(self.source))

    def test_fault_replay_still_recovers_and_none_never_receives_skills(self):
        duplicate = {'tool': 'load_skill', 'arguments': {'name': 'score-extract'}}
        actions = [duplicate, duplicate, {'tool': 'extract_part'},
                   {'tool': 'render_part', 'arguments': {'candidate_id': 'c000'}}, {'tool': 'finish'}]
        for mode in ('history_state', 'projection_state'):
            for policy in ('strict', 'idempotent'):
                receipt = run(self.source, 'P1', self.root / (mode + policy), controller='agent',
                              skill_mode='progressive', adapter=ReplayController(actions), context_mode=mode, load_policy=policy)
                self.assertEqual(receipt['hard_pass'], policy == 'idempotent')
                self.assertEqual(receipt['load_acknowledgments'], int(policy == 'idempotent'))
            class NoneAware(ReplayController):
                def next_action(inner, history, tools, max_output_tokens):
                    card = next(h['state_card'] for h in history if 'state_card' in h)
                    self.assertEqual(card['loaded_skills'], {})
                    self.assertEqual(card['loaded_references'], {})
                    self.assertNotIn('load_skill', [t['name'] for t in tools])
                    return super().next_action(history, tools, max_output_tokens)
            run(self.source, 'P1', self.root / (mode + 'none'), controller='agent',
                adapter=NoneAware([{'tool': 'escalate', 'arguments': {'reason': 'test'}}]), context_mode=mode)

    def test_shrinking_input_rebounds_estimate_and_overrun_prevents_tools(self):
        self.assertEqual(projection.input_estimate(100, 3000, 10000), 612)
        self.assertEqual(projection.input_estimate(10100, 3000, 10000), 3612)
        class Overrun(ReplayController):
            model = 'metered'
            def next_action(inner, history, tools, max_output_tokens):
                inner.last_usage = {'tokens_in': 17000, 'tokens_out': 1, 'cache_read': 0, 'cache_write': None}
                return super().next_action(history, tools, max_output_tokens)
        for mode in ('history_state', 'projection_state'):
            folder = self.root / (mode + 'overrun')
            receipt = run(self.source, 'P1', folder, controller='agent', context_mode=mode,
                          adapter=Overrun([{'tool': 'extract_part'}]))
            self.assertEqual(receipt['stop_reason'], 'token_limit')
            self.assertEqual(receipt['domain_calls'], 0)
            events = self.read_run(folder)[2]
            self.assertEqual([e['cause'] for e in events if e['event_type'] == 'budget_guard'], ['observed_overrun'])

    def test_new_projection_does_not_bypass_repeated_action_guard(self):
        action = {'tool': 'inspect_score', 'arguments': {}}
        for mode in ('history_state', 'projection_state'):
            receipt = run(self.source, 'P1', self.root / (mode + 'repeat'), controller='agent',
                          context_mode=mode, adapter=ReplayController([action, action]))
            self.assertEqual(receipt['stop_reason'], 'repeated_action')
            self.assertEqual(receipt['domain_calls'], 1)


class DiagnosticTests(unittest.TestCase):
    def test_missing_first_modification_is_not_imputed_and_dry_run_does_not_count(self):
        events = [{'event_type': 'model_usage', 'tokens_in': 100, 'tokens_out': 10},
                  {'event_type': 'tool_result', 'tool_name': 'apply_layout_patch', 'tool_ok': True,
                   'arguments': {'dry_run': True}, 'result': {'artifacts': []}}]
        m = run_metrics(events, max_pages=1)
        self.assertIsNone(m['T_first'])
        self.assertIsNone(m['R_first'])
        self.assertFalse(m['modification_started'])
        self.assertEqual(quantiles([None, 10, 20])['n_missing'], 1)

    def test_real_candidate_witness_required_and_duplicate_evidence_classified(self):
        record = {'id': 'c000', 'hashes': {'xml': 'x', 'pdf': 'p'}, 'layout': {'scale': 70, 'margin_mm': 12},
                  'verification': {'hard_pass': True, 'findings': [{'code': 'sparse_last_page'}]}}
        events = [{'event_type': 'model_usage', 'tokens_in': 100, 'tokens_out': 10},
                  {'event_type': 'tool_result', 'tool_name': 'render_part', 'tool_ok': True,
                   'arguments': {}, 'result': {'artifacts': [record]}},
                  {'event_type': 'tool_result', 'tool_name': 'verify_part', 'tool_ok': True,
                   'arguments': {}, 'result': {'artifacts': [record]}},
                  {'event_type': 'tool_result', 'tool_name': 'apply_layout_patch', 'tool_ok': False,
                   'arguments': {}, 'result': {'artifacts': []}}]
        m = run_metrics(events, max_pages=1)
        self.assertEqual(m['repeat_evidence_calls'], 1)
        self.assertIsNone(m['T_first'])
        new = copy.deepcopy(record); new['id'] = 'c001'
        events += [{'event_type': 'model_usage', 'tokens_in': 200, 'tokens_out': 20},
                   {'event_type': 'tool_result', 'tool_name': 'apply_layout_patch', 'tool_ok': True,
                    'arguments': {}, 'result': {'artifacts': [new]}}]
        m = run_metrics(events, max_pages=1)
        self.assertEqual(m['T_first'], 330)
        self.assertEqual(m['R_first'], 2)

    def test_frozen_specs_and_schedule_have_exact_coverage(self):
        validate_specs()
        spec = json.loads((ROOT / 'docs/p2c-specs/experiment.json').read_text(encoding='utf-8'))
        tasks = [t for t in json.loads((ROOT / 'benchmarks/p2-hard-v2/tasks.json').read_text(encoding='utf-8')) if t['split'] == 'development']
        cells = schedule(tasks, spec)
        self.assertEqual(cells, schedule(tasks, spec))
        self.assertEqual(len(cells), 144)
        self.assertEqual(len({(c['task_id'], c['condition']['id'], c['repeat']) for c in cells}), 144)
        self.assertTrue(all(t['split'] == 'development' for t in tasks))


if __name__ == '__main__':
    unittest.main()
