"""Bounded layout-agent tool feedback tests (no model, no rendering)."""
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock

from score_parts import layout_agent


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

    def _fake_root(self):
        root = ET.Element("score-partwise")
        part = ET.SubElement(root, "part", {"id": "P1"})
        for number in range(1, 9):
            ET.SubElement(part, "measure", {"number": str(number)})
        return root


if __name__ == "__main__":
    unittest.main()
