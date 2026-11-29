"""Bounded layout-agent tool feedback tests (no model, no rendering)."""
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock

from score_parts import investigation, layout_agent


class LayoutAgentFeedbackTests(unittest.TestCase):
    def metrics(self, pages=2):
        return {"pages": [[[1, 2], [3, 4]], [[5, 6], [7, 8]]][:pages],
                "staff_mm": 7.1, "pdf_sha256": "x"}

    def measures(self, count=8):
        root = ET.Element("score-partwise")
        part = ET.SubElement(root, "part", {"id": "P1"})
        for number in range(1, count + 1):
            ET.SubElement(part, "measure", {"number": str(number)})
        return root.find("./part[@id='P1']").findall("measure")

    def test_rests_page_message_explains_break_page_semantics(self):
        with self.assertRaises(ValueError) as caught:
            layout_agent._rests(self.metrics(), self.measures(), 2)
        self.assertIn("1–1", str(caught.exception))
        self.assertIn("第 1 页与第 2 页之间", str(caught.exception))

    def test_render_page_message_explains_break_page_semantics(self):
        args = {"page": 2, "break_before": 5}
        with self.assertRaises(ValueError) as caught:
            layout_agent._render(Path("."), Path("s.musicxml"), {}, {"pages": 2},
                                 self.metrics(), self.metrics(), self.measures(), args)
        self.assertIn("page 指被断开的谱页", str(caught.exception))
        self.assertIn("page=N-1", str(caught.exception))

    def test_render_scale_message_rejects_ratio(self):
        with self.assertRaises(ValueError) as caught:
            layout_agent._render(Path("."), Path("s.musicxml"), {}, {"pages": 2},
                                 self.metrics(), self.metrics(), self.measures(), {"scale": 0.987})
        self.assertIn("不能用 0–1 的比例", str(caught.exception))

    def test_render_unknown_argument_lists_available_keys(self):
        with self.assertRaises(ValueError) as caught:
            layout_agent._render(Path("."), Path("s.musicxml"), {}, {"pages": 2},
                                 self.metrics(), self.metrics(), self.measures(), {"foo": 1})
        self.assertIn("未知参数", str(caught.exception))
        self.assertIn("break_before", str(caught.exception))

    def test_run_round_budget_is_six_by_default(self):
        calls = []

        def decide(context):
            calls.append(context)
            return {"tool": "inspect", "arguments": {}}

        original = {"id": "P1", "file": "x.pdf", "pages": 2}
        with mock.patch.object(layout_agent, "_metrics", return_value=self.metrics()), \
                mock.patch.object(layout_agent, "_read_musicxml", return_value=self._fake_root()):
            result = layout_agent.run_round(Path("."), Path("s.musicxml"), {}, original, original,
                                            1, [], decide)
        self.assertEqual(len(calls), layout_agent.DECISION_LIMIT)
        self.assertEqual(result["message"], "本轮决策次数已用完")
        self.assertIsNone(result["candidate"])

    def test_run_round_finish_message_stops_early(self):
        def decide(context):
            return {"tool": "finish", "arguments": {"message": "保留原版"}}

        original = {"id": "P1", "file": "x.pdf", "pages": 2}
        with mock.patch.object(layout_agent, "_metrics", return_value=self.metrics()), \
                mock.patch.object(layout_agent, "_read_musicxml", return_value=self._fake_root()):
            result = layout_agent.run_round(Path("."), Path("s.musicxml"), {}, original, original,
                                            1, [], decide)
        self.assertEqual(result["message"], "保留原版")
        self.assertEqual(len(result["observations"]), 0)


    def test_render_rejects_boundary_below_minimum_rest(self):
        rests = {"page": 1, "current_before": 5,
                 "options": [{"before": 5, "rest_seconds": 0.81},
                             {"before": 6, "rest_seconds": 4.05}]}
        with mock.patch.object(layout_agent, "_rests", return_value=rests):
            with self.assertRaises(ValueError) as caught:
                layout_agent._render(Path("."), Path("s.musicxml"), {}, {"pages": 2},
                                     self.metrics(), self.metrics(), self.measures(),
                                     {"page": 1, "break_before": 5}, minimum_rest_seconds=2.0)
        self.assertIn("低于门槛", str(caught.exception))
        self.assertIn("4.05", str(caught.exception))

    def test_run_round_passes_threshold_and_records_calls(self):
        seen = []

        def decide(context):
            seen.append(context)
            return {"tool": "finish", "arguments": {"message": "保留原版"},
                    "_meta": {"seconds": 1.25, "usage": {"total_tokens": 123}}}

        original = {"id": "P1", "file": "x.pdf", "pages": 2}
        with mock.patch.object(layout_agent, "_metrics", return_value=self.metrics()), \
                mock.patch.object(layout_agent, "_read_musicxml", return_value=self._fake_root()):
            result = layout_agent.run_round(Path("."), Path("s.musicxml"), {}, original, original,
                                            1, [], decide, minimum_rest_seconds=2.0)
        self.assertEqual(seen[0]["minimum_rest_seconds"], 2.0)
        self.assertEqual(seen[0]["current_page_start"], 5)
        self.assertEqual(result["calls"][0]["meta"]["usage"]["total_tokens"], 123)
        self.assertGreaterEqual(result["elapsed_seconds"], 0)
        self.assertEqual(result["render_count"], 0)

    def test_render_allows_inherited_visibility_findings(self):
        candidate = self._render_with_findings(
            [{"code": "measure_visibility", "severity": "review"}],
            [{"code": "measure_visibility", "severity": "review"}])
        self.assertEqual(candidate["pages"], 2)

    def test_render_rejects_new_visibility_findings(self):
        with self.assertRaises(ValueError) as caught:
            self._render_with_findings(
                [{"code": "measure_visibility", "severity": "review"}],
                [{"code": "measure_visibility", "severity": "review"},
                 {"code": "edge_ink", "severity": "warning"}])
        self.assertIn("新增了 1 条", str(caught.exception))
        self.assertIn("原版已有 1 条", str(caught.exception))

    def _render_with_findings(self, base_findings, candidate_findings):
        metrics = self.metrics()
        base = dict(metrics, findings=list(base_findings))
        pages = [[1, 2], [3, 4]], [[5, 6], [7, 8]]
        candidate = {"file": "layout-x/x.pdf", "pages": 2,
                     "findings": list(candidate_findings)}

        def fake_candidate(_batch, _source, _score, _part, _scale, _margin, *, layout=None, on_layout=None):
            if on_layout:
                on_layout({"pages": pages, "staff_mm": 7.1})
            return dict(candidate)

        rests = {"page": 1, "current_before": 5,
                 "options": [{"before": 5, "rest_seconds": 1.0}]}
        with mock.patch.object(layout_agent, "_rests", return_value=rests), \
                mock.patch.object(layout_agent, "_score_tempo", return_value=None), \
                mock.patch.object(layout_agent, "_read_musicxml", return_value=self._fake_root()), \
                mock.patch.object(layout_agent, "layout_candidate", side_effect=fake_candidate), \
                mock.patch.object(layout_agent, "digest", return_value="x"), \
                mock.patch.object(layout_agent.shutil, "rmtree", return_value=None):
            current = {"id": "P1", "file": "x.pdf", "pages": 2, "layout": None,
                       "scale": 70, "margin_mm": 12, "findings": list(base_findings)}
            return layout_agent._render(Path("."), Path("s.musicxml"), {"title": "t"},
                                        current, metrics, base, self.measures(8),
                                        {"page": 1, "break_before": 5})

    def _fake_root(self):
        root = ET.Element("score-partwise")
        part = ET.SubElement(root, "part", {"id": "P1"})
        for number in range(1, 9):
            ET.SubElement(part, "measure", {"number": str(number)})
        return root


class CommonRestTest(unittest.TestCase):
    """_common_rest must join rest windows across every staff and voice."""

    DIV = 4

    def _measure(self, number, staves, tempo=None):
        measure = ET.Element("measure", {"number": str(number)})
        attrs = ET.SubElement(measure, "attributes")
        ET.SubElement(attrs, "divisions").text = str(self.DIV)
        time = ET.SubElement(attrs, "time")
        ET.SubElement(time, "beats").text = "4"
        ET.SubElement(time, "beat-type").text = "4"
        if tempo:
            ET.SubElement(measure, "sound", {"tempo": str(tempo)})
        for index, pattern in enumerate(staves):
            if index:
                backup = ET.SubElement(measure, "backup")
                ET.SubElement(backup, "duration").text = "16"
            for kind, duration in pattern:
                note = ET.SubElement(measure, "note")
                if kind == "rest":
                    ET.SubElement(note, "rest")
                else:
                    ET.SubElement(note, "pitch", {"step": "C", "octave": "4"})
                ET.SubElement(note, "duration").text = str(duration)
                ET.SubElement(note, "voice").text = "1"
                ET.SubElement(note, "staff").text = str(index + 1)
        return measure

    def test_common_rest_sums_tail_and_head_across_staves(self):
        intro = self._measure(1, [[("note", 16)], [("note", 16)]], tempo=120)
        tail = self._measure(2, [[("note", 4), ("rest", 12)], [("rest", 16)]])
        head = self._measure(3, [[("rest", 4), ("note", 12)], [("rest", 8), ("note", 8)]])
        result = investigation._common_rest([intro, tail, head], 2, 3)
        self.assertAlmostEqual(result["rest_seconds"], 2.0, places=2)
        self.assertEqual(result["basis"]["tail_quarters"], 3.0)
        self.assertEqual(result["basis"]["head_quarters"], 1.0)
        self.assertIn("共同休止", result["timing_reason"])

    def test_fallback_tempo_from_another_part(self):
        intro = self._measure(1, [[("note", 16)], [("note", 16)]])
        tail = self._measure(2, [[("note", 4), ("rest", 12)], [("rest", 16)]])
        head = self._measure(3, [[("rest", 4), ("note", 12)], [("rest", 8), ("note", 8)]])
        self.assertIsNone(investigation._common_rest([intro, tail, head], 2, 3)["rest_seconds"])
        result = investigation._common_rest([intro, tail, head], 2, 3, fallback_tempo=120)
        self.assertAlmostEqual(result["rest_seconds"], 2.0, places=2)
        self.assertIn("其他声部", result["timing_reason"])

    def test_other_staff_playing_at_boundary_rejects_turn(self):
        intro = self._measure(1, [[("note", 16)], [("note", 16)]], tempo=120)
        tail = self._measure(2, [[("note", 4), ("rest", 12)], [("note", 16)]])
        head = self._measure(3, [[("rest", 4), ("note", 12)], [("note", 8), ("note", 8)]])
        result = investigation._common_rest([intro, tail, head], 2, 3)
        self.assertEqual(result["rest_seconds"], 0.0)
        self.assertIn("仍有声部", result["timing_reason"])
        self.assertEqual(result["basis"]["last_sounding_staffs"], ["2"])


if __name__ == "__main__":
    unittest.main()
