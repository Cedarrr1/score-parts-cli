import copy
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree as ET

from reportlab.pdfgen import canvas

from score_parts.agent import run, ReplayController
from score_parts.agent_tools import Workbench, sha, write_json
from score_parts.verifier import verify_part
from score_parts.engine import _read_musicxml, _single_part, _page_label
from score_parts.batch import make_bundle
from score_parts.benchmark import generate, summarize, routing_matrix, oracle
from score_parts.model_adapter import APIController
from score_parts.agent_bundle import bundle
from test_product import MINIMAL


class VerifierTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.score = self.folder / "score.musicxml"
        self.score.write_text(MINIMAL, encoding="utf-8")
        self.part = self.folder / "part.musicxml"
        self.part.write_bytes(_single_part(_read_musicxml(self.score), "P1"))

    def verify(self):
        return verify_part(self.score, self.part, "P1")

    def test_normalization_and_layout_changes(self):
        root = ET.parse(self.part).getroot()
        measure = root.find("./part/measure")
        measure.set("width", "600")
        measure.find("note").set("default-x", "40")
        ET.SubElement(measure, "print", {"new-page": "yes"})
        ET.indent(root)
        ET.ElementTree(root).write(self.part, encoding="utf-8")
        result = self.verify()
        self.assertTrue(result["hard_pass"])
        self.assertEqual(result["coverage"]["musical_page_turns"], "not_checked")
        self.assertTrue(result["review_required"])

    def test_content_mutations_are_localized(self):
        original = self.part.read_bytes()
        for path, value in [("./part/measure/note/pitch/step", "D"),
                            ("./part/measure/note/pitch/octave", "6"),
                            ("./part/measure/note/duration", "2")]:
            with self.subTest(path=path):
                root = ET.fromstring(original)
                root.find(path).text = value
                ET.ElementTree(root).write(self.part, encoding="utf-8")
                report = self.verify()
                issue = next(i for i in report["findings"] if i["code"] == "E_MEASURE_CONTENT")
                self.assertEqual(issue["measure_index"], 1)
                self.assertIn(path.split("/")[-1], issue["evidence"])
                self.assertFalse(report["hard_pass"])

    def test_missing_measure_duplicate_part_and_transpose(self):
        original = self.part.read_bytes()
        root = ET.fromstring(original)
        root.find("part").remove(root.find("./part/measure"))
        ET.ElementTree(root).write(self.part, encoding="utf-8")
        self.assertIn("E_MEASURE_COUNT", [x["code"] for x in self.verify()["findings"]])
        root = ET.fromstring(original)
        root.append(copy.deepcopy(root.find("part")))
        ET.ElementTree(root).write(self.part, encoding="utf-8")
        self.assertFalse(self.verify()["hard_pass"])
        root = ET.fromstring(original)
        transpose = ET.SubElement(root.find("./part/measure/attributes"), "transpose")
        ET.SubElement(transpose, "chromatic").text = "-2"
        ET.ElementTree(root).write(self.score, encoding="utf-8")
        self.part.write_bytes(original)
        self.assertFalse(self.verify()["hard_pass"])

    def test_header_only_pdf_fails(self):
        pdf = self.folder / "header.pdf"
        pdf.write_bytes(_page_label("测试曲", "Violin", 1))
        result = verify_part(self.score, self.part, "P1", pdf)
        self.assertFalse(result["hard_pass"])
        self.assertIn("blank_page", [x["code"] for x in result["findings"]])

    def test_malformed_input_is_execution_error(self):
        self.part.write_text("<broken>")
        result = self.verify()
        self.assertTrue(result["execution_error"])
        self.assertFalse(result["hard_pass"])


class ControllerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.score = self.folder / "score.musicxml"
        self.score.write_text(MINIMAL, encoding="utf-8")

    def test_workflow_persists_candidate_and_receipt(self):
        before = sha(self.score)
        receipt = run(self.score, "P1", self.folder / "run")
        self.assertTrue(receipt["hard_pass"])
        self.assertEqual(receipt["status"], "awaiting_review")
        self.assertEqual(before, sha(self.score))
        self.assertIsNone(receipt["cost_usd"])
        self.assertTrue((self.folder / "run/candidates/c000/part.musicxml").is_file())
        self.assertFalse(receipt["reviewed"])

    def test_dry_run_and_layout_limits(self):
        bench = Workbench(self.score, "P1", self.folder / "work")
        result = bench.call("extract_part", {"dry_run": True})
        self.assertTrue(result["ok"])
        self.assertEqual(bench.candidates, {})
        bench.call("extract_part")
        self.assertFalse(bench.call("render_part", {"candidate_id": "../source", "scale": 70})["ok"])
        self.assertFalse(bench.call("render_part", {"candidate_id": "c000", "scale": 25})["ok"])
        self.assertTrue(bench.call("render_part", {"candidate_id": "c000"})["ok"])
        self.assertFalse(bench.call("apply_layout_patch", {"candidate_id": "c000", "scale": 70})["ok"])
        self.assertTrue(bench.call("apply_layout_patch", {"candidate_id": "c000", "scale": 65})["ok"])
        self.assertIsNotNone(bench.candidates["c001"]["verification"])
        self.assertEqual(bench.candidates["c001"]["parent"], "c000")

    def test_none_arm_hides_skills_and_repeated_action_stops(self):
        actions = [{"tool": "inspect_score", "arguments": {}}] * 3
        receipt = run(self.score, "P1", self.folder / "run", controller="agent", adapter=ReplayController(actions))
        self.assertEqual(receipt["stop_reason"], "repeated_action")
        transcript = json.loads((self.folder / "run/transcript.json").read_text(encoding="utf-8"))
        self.assertNotIn("Skill index", transcript[0]["system"])
        self.assertNotIn("load_skill", transcript[0]["system"])

    def test_progressive_load_and_escalation(self):
        actions = [{"tool": "load_skill", "arguments": {"name": "qa-triage"}},
                   {"tool": "load_reference", "arguments": {"name": "qa-triage"}},
                   {"tool": "escalate", "arguments": {"reason": "Ambiguous assignment"}}]
        receipt = run(self.score, "P1", self.folder / "run", controller="agent", skill_mode="progressive",
                      adapter=ReplayController(actions))
        self.assertEqual(receipt["status"], "escalated")
        events = (self.folder / "run/events.jsonl").read_text(encoding="utf-8")
        self.assertIn('"event_type": "skill_loaded"', events)
        self.assertIn('"event_type": "reference_loaded"', events)
        self.assertFalse(receipt["hard_pass"])

    def test_repair_no_progress_and_best_candidate_selection(self):
        actions = [{"tool": "extract_part", "arguments": {}},
                   {"tool": "render_part", "arguments": {"candidate_id": "c000"}},
                   {"tool": "apply_layout_patch", "arguments": {"candidate_id": "c000", "scale": 65}},
                   {"tool": "apply_layout_patch", "arguments": {"candidate_id": "c001", "scale": 60}},
                   {"tool": "finish", "arguments": {}}]
        receipt = run(self.score, "P1", self.folder / "run", controller="agent", adapter=ReplayController(actions))
        self.assertEqual(receipt["stop_reason"], "no_progress")
        self.assertEqual(receipt["selected_candidate"], "c000")

    def test_scale_changes_real_pagination_and_rules_meet_target(self):
        source = Path(__file__).resolve().parents[1] / "benchmarks/pilot-v0/f13-v0.musicxml"
        receipt = run(source, "P1", self.folder / "layout", controller="rules", max_pages=1)
        original = json.loads((self.folder / "layout/candidates/c000/candidate.json").read_text(encoding="utf-8"))
        self.assertGreater(original["verification"]["metrics"]["pages"], 1)
        self.assertEqual(receipt["verification"]["metrics"]["pages"], 1)
        self.assertEqual(receipt["status"], "awaiting_review")
        self.assertNotEqual(receipt["selected_candidate"], "c000")

    def test_source_change_and_final_candidate_tampering(self):
        bench = Workbench(self.score, "P1", self.folder / "work")
        self.score.write_text(MINIMAL.replace("<step>C</step>", "<step>D</step>"), encoding="utf-8")
        self.assertEqual(bench.call("extract_part")["error_code"], "E_SOURCE_CHANGED")

    def test_hard_findings_block_bundle_before_review_flag(self):
        directory = self.folder / "batch"
        directory.mkdir()
        manifest = {"reviewed": False, "scores": [{"outputs": [{"findings": [{"severity": "error"}]}]}]}
        write_json(directory / "manifest.json", manifest)
        with self.assertRaises(ValueError):
            make_bundle(directory, confirm_review=True)
        self.assertFalse(json.loads((directory / "manifest.json").read_text(encoding="utf-8"))["reviewed"])

    def test_explicit_bundle_rechecks_hashes_and_requires_review(self):
        receipt = run(self.score, "P1", self.folder / "run")
        with self.assertRaises(ValueError):
            bundle(self.folder / "run")
        archive = bundle(self.folder / "run", confirm_review=True)
        self.assertTrue(archive.is_file())
        packaged = json.loads((self.folder / "run/delivery.receipt.json").read_text(encoding="utf-8"))
        self.assertTrue(packaged["reviewed"])
        self.assertTrue(packaged["packaged"])
        pdf = self.folder / "run" / receipt["artifacts"]["pdf"]["path"]
        pdf.write_bytes(pdf.read_bytes() + b"tampered")
        with self.assertRaisesRegex(ValueError, "changed"):
            bundle(self.folder / "run", confirm_review=True)

    def test_controller_tampering_cannot_pass_final_receipt(self):
        actions = [{"tool": "extract_part", "arguments": {}},
                   {"tool": "render_part", "arguments": {"candidate_id": "c000"}}]
        class Tamper(ReplayController):
            def next_action(inner, history, tools, max_output_tokens):
                if len(history) == 4:
                    path = self.folder / "run/candidates/c000/part.pdf"
                    path.write_bytes(path.read_bytes() + b"tampered")
                    return {"tool": "finish", "arguments": {}}
                return super().next_action(history, tools, max_output_tokens)
        receipt = run(self.score, "P1", self.folder / "run", controller="agent", adapter=Tamper(actions))
        self.assertFalse(receipt["hard_pass"])
        self.assertEqual(receipt["status"], "escalated")

    def test_measured_input_allows_replanning_without_raising_budget(self):
        class Metered(ReplayController):
            model = "test-model"
            def next_action(inner, history, tools, max_output_tokens):
                inner.last_usage = {"tokens_in": 100, "tokens_out": 10, "cache_read": 0, "cache_write": None}
                return super().next_action(history, tools, max_output_tokens)
        actions = [{"tool": "load_skill", "arguments": {"name": "layout-repair"}},
                   {"tool": "escalate", "arguments": {"reason": "Unsupported musical decision"}}]
        receipt = run(self.score, "P1", self.folder / "run", controller="agent", skill_mode="progressive",
                      adapter=Metered(actions), token_budget=6000)
        self.assertEqual(receipt["stop_reason"], "escalated")
        self.assertEqual(receipt["controller_calls"], 2)
        self.assertLess(receipt["usage"]["tokens_in"] + receipt["usage"]["tokens_out"], 6000)

    def test_failed_api_without_usage_is_unknown_not_free(self):
        class FailedAPI:
            model = "test-model"
            last_usage = None
            def next_action(self, history, tools, max_output_tokens):
                raise RuntimeError("Provider unavailable")
        receipt = run(self.score, "P1", self.folder / "run", controller="agent", adapter=FailedAPI())
        self.assertEqual(receipt["stop_reason"], "controller_error")
        self.assertIsNone(receipt["usage"]["tokens_in"])
        self.assertFalse(receipt["usage_complete"])
        self.assertIsNone(receipt["cost_usd"])

    def test_budget_overrun_records_usage_without_executing_action(self):
        class OverBudget:
            model = "test-model"
            last_usage = None
            def next_action(self, history, tools, max_output_tokens):
                self.last_usage = {"tokens_in": 20000, "tokens_out": 10, "cache_read": 0, "cache_write": None}
                return {"tool": "extract_part", "arguments": {}}
        receipt = run(self.score, "P1", self.folder / "run", controller="agent", adapter=OverBudget())
        self.assertEqual(receipt["stop_reason"], "token_limit")
        self.assertGreater(receipt["budget_exceeded_tokens"], 0)
        self.assertEqual(receipt["domain_calls"], 0)


class BenchmarkTests(unittest.TestCase):
    def test_task_splits_counts_and_reproducibility(self):
        with tempfile.TemporaryDirectory() as folder:
            first, second = Path(folder)/"a", Path(folder)/"b"
            matrix = generate(first)
            generate(second)
            self.assertEqual((first/"tasks.json").read_bytes(), (second/"tasks.json").read_bytes())
            tasks = json.loads((first/"tasks.json").read_text(encoding="utf-8"))
            self.assertEqual(len(tasks), 40)
            for split in ("development", "evaluation"):
                subset = [t for t in tasks if t["split"] == split]
                self.assertEqual(sum(t["kind"] == "extraction" for t in subset), 12)
                self.assertEqual(sum(t["kind"] == "layout" for t in subset), 8)
            dev = {t["family"] for t in tasks if t["split"] == "development"}
            holdout = {t["family"] for t in tasks if t["split"] == "evaluation"}
            self.assertFalse(dev & holdout)
            routing = json.loads((first/"routing.json").read_text(encoding="utf-8"))
            self.assertEqual(sum(r["split"] == "evaluation" for r in routing), 40)
            self.assertEqual(matrix["execute"]["runs"], 480)

    def test_controller_errors_do_not_count_as_correct_escalation(self):
        dataset = Path(__file__).resolve().parents[1] / "benchmarks/pilot-v0"
        tasks = json.loads((dataset / "tasks.json").read_text(encoding="utf-8"))
        task = next(t for t in tasks if t["id"] == "f15-v1")
        receipt = {"status": "escalated", "stop_reason": "controller_error", "hard_pass": False}
        self.assertFalse(oracle(task, dataset, receipt, dataset))

    def test_pass3_and_paired_family_bootstrap(self):
        rows = []
        for arm, successes in (("a", [True, True, False]), ("b", [True]*3)):
            rows += [{"arm": arm, "task_id": "t1", "family": "f1", "success": success} for success in successes]
        result = summarize(rows, bootstrap_samples=100)
        self.assertEqual(result["arms"]["a"]["pass^3"], 0)
        self.assertEqual(result["arms"]["b"]["pass^3"], 1)
        self.assertAlmostEqual(result["paired_differences"][0]["delta_right_minus_left"], 1/3)

    def test_routing_replay_does_not_claim_execution(self):
        with tempfile.TemporaryDirectory() as folder:
            dataset, output = Path(folder)/"data", Path(folder)/"out"
            generate(dataset)
            result = routing_matrix(dataset, output, repeats=1, limit=1,
                                    adapter_factory=lambda: ReplayController([{"tool": "select_skills", "arguments": {"names": []}}]))
            row = json.loads((output/"routing-results.jsonl").read_text(encoding="utf-8").splitlines()[0])
            self.assertEqual(row["execution"], "not_measured")
            self.assertIn("D1-three", result)


class AdapterTests(unittest.TestCase):
    def test_api_tool_call_and_usage_are_parsed(self):
        from types import SimpleNamespace
        with patch.dict("os.environ", {"SCORE_PARTS_API_KEY": "test-only", "SCORE_PARTS_MODEL": "fake"}), patch("openai.OpenAI") as client:
            client.return_value.responses.create.return_value = SimpleNamespace(
                usage=SimpleNamespace(input_tokens=100, output_tokens=20,
                                      input_tokens_details=SimpleNamespace(cached_tokens=40)),
                output=[SimpleNamespace(type="function_call", name="finish", arguments="{}")])
            adapter = APIController()
            action = adapter.next_action([{"system": "test"}, {"task": "test"}], [], 512)
            self.assertEqual(action["tool"], "finish")
            self.assertEqual(adapter.last_usage["cache_read"], 40)
            self.assertEqual(adapter.last_usage["tokens_in"], 100)
            self.assertIsNone(adapter.last_usage["cache_write"])
            self.assertFalse(client.return_value.responses.create.call_args.kwargs["parallel_tool_calls"])

    def test_multi_call_provider_replans_after_first_action(self):
        from types import SimpleNamespace
        with patch.dict("os.environ", {"SCORE_PARTS_API_KEY": "test-only", "SCORE_PARTS_MODEL": "fake", "SCORE_PARTS_REASONING_EFFORT": "none"}), patch("openai.OpenAI") as client:
            client.return_value.responses.create.return_value = SimpleNamespace(
                usage=SimpleNamespace(input_tokens=100, output_tokens=30,
                                      input_tokens_details=SimpleNamespace(cached_tokens=0)),
                output=[SimpleNamespace(type="function_call", name="inspect_score", arguments="{}"),
                        SimpleNamespace(type="function_call", name="extract_part", arguments="{}")])
            adapter = APIController()
            action = adapter.next_action([{"system": "test"}, {"task": "test"}], [], 512)
            self.assertEqual(action["tool"], "inspect_score")
            self.assertEqual(adapter.last_response_meta["unexecuted_tools"], ["extract_part"])
            args = client.return_value.responses.create.call_args.kwargs
            self.assertEqual(args["reasoning"], {"effort": "none"})
            self.assertFalse(args["store"])
            self.assertNotIn("api_key", adapter.configuration)

    def test_missing_configuration_fails_explicitly(self):
        with patch.dict("os.environ", {}, clear=True):
            with self.assertRaisesRegex(ValueError, "SCORE_PARTS_API_KEY"):
                APIController()


if __name__ == "__main__":
    unittest.main()
