from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from score_parts.layout_preferences import Preferences
from score_parts.layout_router import model_context
from score_parts.task_controller import Phase, TaskController
from score_parts.task_memory import record, references, lineage


class RuntimeTests(TestCase):
    def test_comparison_cannot_grant_from_subset(self):
        ctl = TaskController("P")
        ctl.rule("最多2页")
        ctl.rule("2页排不下才允许3页")
        primary = dict(pages=2, staff_mm=5, rest=2)
        extra = dict(pages=3, staff_mm=6, rest=2)
        self.assertFalse(ctl.comparison([extra], [primary, extra], complete=True))
        self.assertFalse(ctl.comparison([extra], [extra], complete=False))
        self.assertEqual(ctl.comparison([extra], [extra], complete=True), [extra])

    def test_manual_and_rule_follow_same_grant_and_undo_rules(self):
        for manual in (False, True):
            with self.subTest(manual=manual):
                ctl = TaskController("P", {"pages": 1}, {"pages": "8"})
                if manual:
                    ctl.manual("pages", 2)
                    ctl.manual("fallback_pages", 3)
                else:
                    ctl.rule("最多2页")
                    ctl.rule("如果2页排不下才允许3页")
                self.assertEqual(ctl.state.grant.limit, 3)
                ctl.rule("谱表最低5毫米")
                ctl.rule("只撤销页数修改")
                self.assertEqual(ctl.state.goal, Preferences(pages=1, staff=5))
                self.assertIsNone(ctl.state.grant)
                self.assertEqual(ctl.state.origins, {"pages": "8"})

    def test_rejection_is_atomic_and_blocks_delivery(self):
        ctl = TaskController("P")
        ctl.rule("最多2页")
        before = ctl.manifest_fields()
        with self.assertRaises(ValueError):
            ctl.rule("如果2页排不下才允许1页")
        self.assertEqual(ctl.phase, Phase.PENDING)
        self.assertEqual(ctl.manifest_fields(), before)
        ctl.manual("staff", 5)
        self.assertEqual(ctl.phase, Phase.PENDING)
        self.assertFalse(ctl.solve([dict(pages=1, staff_mm=6, rest=2)], complete=True)[0])
        with self.assertRaises(ValueError):
            ctl.authorize(ctl.revision, {}, [], complete=True)

    def test_stale_or_modified_model_proposal(self):
        ctl = TaskController("P")
        text = "先把用纸张数压到最低"
        context = model_context(text, [])
        ctl.draft(text)
        proposal = ctl.propose(ctl.revision, context, dict(tool="preferences",
                               arguments=dict(priority="省纸")), None)
        self.assertEqual(ctl.state.goal, Preferences())
        with self.assertRaises(ValueError):
            ctl.confirm(replace(proposal, goal=Preferences(pages=99)))
        ctl.draft("先不改")
        ctl.draft(text)
        with self.assertRaises(ValueError):
            ctl.confirm(proposal)
        self.assertEqual(ctl.manifest_fields()["preference_history"], [])

    def test_search_revision_and_scoped_fallback(self):
        ctl = TaskController("P")
        ctl.rule("最多2页")
        ctl.rule("2页排不下才允许3页")
        old = ctl.begin_search()
        ctl.scope(1, True)
        self.assertFalse(ctl.finish_search(old))
        self.assertTrue(ctl.pagination_goal()["reflow_only"])
        rows = [dict(pages=3, staff_mm=5, rest=2)]
        self.assertFalse(ctl.solve(rows, complete=True)[0])
        ctl.scope(0, False)
        new = ctl.begin_search()
        self.assertTrue(ctl.finish_search(new))
        self.assertFalse(ctl.finish_search(new))
        self.assertEqual(ctl.solve(rows, complete=True)[0], rows)

    def test_manifest_and_graph_roundtrip(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            parts = [dict(id="P", pages=2, file=f"{i}.pdf") for i in range(3)]
            for part in parts:
                (root / part["file"]).write_bytes(part["file"].encode())
            score = {}
            ctl = TaskController("P")
            ctl.rule("最多2页")
            ctl.rule("2页排不下才允许3页")
            ctl.rule("保存为排练版")
            parts[1].update(ctl.manifest_fields())
            record(score, root, parts[0], parts[1])
            refs = {r["event"]: r for r in references(json.loads(json.dumps(score)), "P")}
            first = next(iter(refs))
            ctl = TaskController("P", parts[1]["layout_preferences"])
            self.assertIsNone(ctl.state.grant)
            self.assertEqual(ctl.state.goal.fallback_pages, 0)
            ctl.historical("继承排练版全部限制，选最省纸的", refs, root)
            self.assertIsNone(ctl.state.grant)
            self.assertEqual(ctl.state.origins["pages"], first)
            ctl.manual("pages", 4)
            ctl.rule("只撤销页数修改")
            parts[2].update(ctl.manifest_fields())
            record(score, root, parts[1], parts[2], origins=ctl.state.origins)
            index = {r["event"]: r for r in references(score, "P")}
            head = next(iter(index))
            self.assertEqual(lineage(index, head, "pages"), [head, first])
            self.assertEqual(index[head]["preferences"]["pages"], 2)
            self.assertEqual(len(index[head]["requests"]), 3)
            (root / parts[1]["file"]).write_bytes(b"changed")
            with self.assertRaises(ValueError):
                ctl.historical("继承排练版全部限制，选最省纸的", refs, root)
            self.assertEqual(ctl.phase, Phase.PENDING)

    def test_old_lineage_and_recall(self):
        self.assertEqual(lineage({"1": {}}, "1", "pages"), ["1"])
        ctl = TaskController("P", {"staff": 5}, {"priority": "3"})
        ctl.recall("4", dict(pages=3, fallback_pages=4))
        self.assertEqual(ctl.state.origins, {"pages": "4"})
        self.assertIsNone(ctl.state.grant)

    def test_widgets_emit_one_edit_and_never_regrant(self):
        from PySide6.QtWidgets import QApplication
        from score_parts.layout_dialog import LayoutDialog, Search
        app = QApplication.instance() or QApplication(["test", "-platform", "offscreen"])
        with patch.object(Search, "start"):
            dlg = LayoutDialog(None, None, None, {}, dict(id="P", name="Test"))
            dlg.fields["pages"].setValue(2)
            dlg.fields["fallback_pages"].setValue(3)
            dlg.fields["pages"].setValue(1)
            self.assertEqual(dlg.fields["fallback_pages"].value(), 0)
            dlg.feedback.setText("只撤销页数修改")
            dlg.update_preferences()
            self.assertIsNone(dlg.grant)
            self.assertEqual(dlg.preferences(), Preferences(pages=2))
            turns = dlg.controller.manifest_fields()["preference_history"]
            self.assertEqual([t["kind"] for t in turns], ["manual"] * 3 + ["undo"])
            dlg.close()

