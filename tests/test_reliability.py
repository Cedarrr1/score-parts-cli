import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from score_parts.agent import run, ReplayController, best_candidate, termination_kind
from score_parts.agent_bundle import bundle, resolve_source
from score_parts.agent_tools import sha, write_json
from score_parts.benchmark import oracle, summarize
from test_product import MINIMAL


class ReliabilityTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.source = self.folder / 'source.musicxml'
        self.source.write_text(MINIMAL, encoding='utf-8')

    def test_page_improvement_beats_larger_scale_and_hard_failure(self):
        def candidate(name, pages, scale, hard=True):
            return {'id': name, 'layout': {'scale': scale}, 'verification': {
                'hard_pass': hard, 'metrics': {'page_excess': pages-1},
                'findings': [{'code': 'E_PAGE_LIMIT'}]}}
        class Bench:
            candidates = {c['id']: c for c in [candidate('c000', 4, 70), candidate('c001', 3, 60), candidate('c002', 1, 70, False)]}
        self.assertEqual(best_candidate(Bench())['id'], 'c001')
        Bench.candidates['c003'] = candidate('c003', 3, 65)
        self.assertEqual(best_candidate(Bench())['id'], 'c003')

    def test_duplicate_layout_across_parents_stops_before_another_model_call(self):
        actions = [
            {'tool': 'extract_part'},
            {'tool': 'render_part', 'arguments': {'candidate_id': 'c000'}},
            {'tool': 'apply_layout_patch', 'arguments': {'candidate_id': 'c000', 'scale': 65}},
            {'tool': 'apply_layout_patch', 'arguments': {'candidate_id': 'c001', 'scale': 70, 'margin_mm': 12}},
            {'tool': 'finish'}]
        receipt = run(self.source, 'P1', self.folder/'run', controller='agent', adapter=ReplayController(actions))
        self.assertEqual(receipt['stop_reason'], 'repeated_action')
        self.assertEqual(receipt['termination_kind'], 'runtime_stop')
        self.assertEqual(receipt['controller_calls'], 4)
        self.assertEqual(len(list((self.folder/'run/candidates').iterdir())), 2)

    def test_budget_stops_are_not_correct_infeasibility_decisions(self):
        from reportlab.pdfgen import canvas
        from score_parts.engine import _read_musicxml, _single_part
        from score_parts.benchmark import musical_facts
        dataset = self.folder
        xml = dataset/'part.musicxml'
        xml.write_bytes(_single_part(_read_musicxml(self.source),'P1'))
        pdf = dataset/'part.pdf'
        page = canvas.Canvas(str(pdf),pagesize=(595.276,841.890))
        for _ in range(2):
            page.drawString(100,600,'Fixture score content'); page.showPage()
        page.save()
        task = {'id':'bounded','family':'f1','source':self.source.name,'source_sha256':sha(self.source),
                'part_id':'P1','max_pages':1,'expected':'escalate',
                'musical_facts':musical_facts(_read_musicxml(xml).find('part'))}
        receipt = {'status':'escalated','hard_pass':True,
            'artifacts':{k:{'path':p.name,'sha256':sha(p)} for k,p in [('xml',xml),('pdf',pdf)]},
            'verification':{'findings':[{'code':'E_PAGE_LIMIT'}]}}
        rows = []
        for reason in ['token_limit', 'action_limit', 'no_progress', 'controller_error', 'escalated']:
            receipt['stop_reason'] = reason
            success = oracle(task, dataset, receipt, dataset)
            self.assertEqual(success, reason == 'escalated')
            rows.append({'arm': 'agent-none', 'task_id': task['id'], 'family': task['family'],
                         'expected': 'escalate', 'success': success, 'stop_reason': reason,
                         'model_initiated_escalation': reason == 'escalated',
                         'termination_kind': termination_kind(reason, 'agent', 'test-model')})
        summary = summarize(rows, bootstrap_samples=10)['arms']['agent-none']
        self.assertEqual(summary['correct_escalation_rate'], .2)
        self.assertEqual(summary['model_correct_escalation_rate'], .2)
        self.assertEqual(summary['termination_counts']['budget_stop'], 2)
        self.assertEqual(summary['termination_counts']['execution_error'], 1)

    def test_runtime_and_model_escalations_are_distinct(self):
        class Model(ReplayController):
            model = 'test-model'
        receipt = run(self.source, 'P1', self.folder/'run', controller='agent', adapter=Model([
            {'tool': 'escalate', 'arguments': {'reason': 'Unsupported musical interpretation'}}]))
        self.assertEqual(receipt['termination_kind'], 'model_escalation')
        self.assertTrue(receipt['model_initiated_escalation'])
        self.assertEqual(termination_kind('escalated', 'rules', 'rules'), 'controller_escalation')
        self.assertEqual(termination_kind('token_limit', 'agent', 'test-model'), 'budget_stop')

    def test_relocated_bundle_preserves_original_evidence_and_rejects_wrong_source(self):
        run_dir = self.folder/'run'
        run(self.source, 'P1', run_dir)
        relocated = self.folder/'relocated.musicxml'
        self.source.rename(relocated)
        originals = {p: p.read_bytes() for p in run_dir.rglob('*') if p.is_file()}
        archive = bundle(run_dir, confirm_review=True, source_override=relocated)
        for path, content in originals.items():
            self.assertEqual(path.read_bytes(), content)
        with zipfile.ZipFile(archive) as z:
            receipt = json.loads(z.read('receipt.json'))
        self.assertEqual(receipt['source_resolution']['method'], 'source_override')
        self.assertEqual(receipt['source_resolution']['source_sha256'], sha(relocated))
        self.assertTrue(receipt['verification']['hard_pass'])
        self.assertEqual(receipt['original_receipt_sha256'], sha(run_dir/'receipt.json'))
        self.assertTrue(archive.with_suffix('.receipt.json').is_file())
        orphan = run_dir/'delivery-v2.receipt.json'
        orphan.write_text('historical sidecar', encoding='utf-8')
        second = bundle(run_dir, confirm_review=True, source_override=relocated)
        self.assertEqual(second.name, 'delivery-v3.zip')
        self.assertEqual(orphan.read_text(encoding='utf-8'), 'historical sidecar')
        relocated.write_text(MINIMAL.replace('<step>C</step>', '<step>D</step>'), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'hash mismatch'):
            bundle(run_dir, confirm_review=True, source_override=relocated)
        self.assertFalse((run_dir/'delivery-v4.zip').exists())

    def test_path_map_checks_root_and_hash(self):
        old = self.folder/'old'
        new = self.folder/'new'
        new.mkdir()
        source = new/'score.musicxml'
        source.write_bytes(self.source.read_bytes())
        plan = {'source': str(old/'score.musicxml'), 'source_sha256': sha(source)}
        mapping = self.folder/'map.json'
        write_json(mapping, {'old_root': str(old), 'new_root': str(new)})
        resolved, audit = resolve_source(plan, path_map=mapping)
        self.assertEqual(resolved, source)
        self.assertEqual(audit['path_map_sha256'], sha(mapping))
        with self.assertRaisesRegex(ValueError, 'outside'):
            resolve_source({**plan, 'source': str(self.source)}, path_map=mapping)
        with self.assertRaisesRegex(ValueError, 'Choose either'):
            resolve_source(plan, path_map=mapping, source_override=source)
        source.write_text('changed', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'hash mismatch'):
            resolve_source(plan, path_map=mapping)

    def test_unresolved_rules_keep_three_page_candidate(self):
        source = Path(__file__).resolve().parents[1]/'benchmarks/pilot-v0/f15-v1.musicxml'
        receipt = run(source, 'P1', self.folder/'rules', controller='rules', max_pages=1)
        self.assertEqual(receipt['verification']['metrics']['pages'], 3)
        self.assertEqual(receipt['verification']['metrics']['page_excess'], 2)
        self.assertTrue(receipt['hard_pass'])
        self.assertFalse(receipt['geometric_pass'])
        self.assertEqual(receipt['status'], 'escalated')
