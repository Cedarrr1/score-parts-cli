"""Role boundaries on branching histories independent of the G13 score fixtures."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from score_parts.layout_router import model_context, validate, decision_schema
from score_parts.task_controller import TaskController, Phase
from score_parts.task_memory import record, references


class RelationTests(TestCase):
    def setUp(self):
        # Adopt order and the two kinds of lineage intentionally disagree.
        self.index = {
            "9": dict(event="9", requests=["保存为演出版"], preferences=dict(pages=6, staff=5),
                      parent="3", origins={"staff":"7"}),
            "7": dict(event="7", requests=[], preferences=dict(pages=7, staff=5),
                      parent="2", origins={"staff":"1"}),
            "3": dict(event="3", requests=[], preferences=dict(pages=3, staff=6),
                      parent="2", origins={}),
            "2": dict(event="2", requests=[], preferences=dict(pages=4, rest=2, fallback_pages=9),
                      parent="1", origins={}),
            "1": dict(event="1", requests=[], preferences=dict(pages=2, staff=5, rest=1),
                      parent=None, origins={}),
        }
        self.ctl = TaskController("P", dict(pages=2, staff=4))
        self.ctl.rule("2页排不下才允许3页")

    def local(self, text):
        self.ctl.draft(text)
        return self.ctl.local_proposal(self.index.values(), self.index.get)

    def test_ancestor_and_scoped_undo(self):
        proposal = self.local("总页数照演出版上两级的改")
        self.assertEqual(proposal.relation_path, ("9","3","2"))
        self.assertEqual(self.ctl.state.goal.pages, 2)
        self.ctl.confirm(proposal)
        self.assertEqual(self.ctl.state.goal.pages, 4)
        self.assertEqual(self.ctl.state.goal.staff, 4)
        self.assertIsNone(self.ctl.state.grant)
        self.ctl.rule("只撤销页数修改")
        self.assertEqual(self.ctl.state.goal.pages, 2)
        self.assertIsNone(self.ctl.state.grant)

    def test_field_path_differs_from_parent(self):
        p = self.local("请继承#9五线谱下限的原始出处")
        self.assertEqual(p.relation_path, ("9","7","1"))
        self.ctl.confirm(p)
        self.assertEqual(self.ctl.state.origins, {"staff":"1"})
        self.assertEqual(self.ctl.manifest_fields()["preference_history"][-1]["relation_path"], ["9","7","1"])

    def test_rest_three_generations(self):
        p = self.local("休止下限沿用#9往上3代的设置")
        self.assertEqual(p.goal.rest, 1)
        self.assertEqual(p.relation_path, ("9","3","2","1"))

    def test_refuse_mixed_and_missing(self):
        for text in ("页数按#9上零级", "页数照#9往上4代", "页数按#9上0级",
                     "按#9父版的页数和休止", "按#9父版的谱表，允许加页",
                     "取#9父版最早来源的页数", "页数取#9父版或者#7父版",
                     "谱表按#9父版，另改成5毫米", "不要用#9的父版页数",
                     "用#9上一版的页数", "取#99父版页数", "页数按#9的父版的父版的父版的父版"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                self.local(text)
            self.assertEqual(self.ctl.phase, Phase.PENDING)
            self.assertEqual(self.ctl.state.goal.pages, 2)

    def test_ambiguous_name(self):
        self.index["7"]["requests"]=["保存为演出版"]
        with self.assertRaises(ValueError):
            self.local("页数用演出版的父版")
        self.assertEqual(self.local("页数用#9的父版").goal.pages, 3)

    def test_corrupt_chain(self):
        for ref in (dict(origins={"staff":"9"}), dict(origins={"staff":"123"}),
                    dict(preferences=dict(staff=4)), dict(event="wrong")):
            with self.subTest(ref=ref), self.assertRaises(ValueError):
                with patch.dict(self.index["7"],ref):
                    self.local("沿用演出版谱表的最初来源")

    def test_model_can_only_name_a_field(self):
        text = "翻动纸张前的空档按演出版上两级的来"
        self.assertIsNone(self.local(text))
        ctx = model_context(text, self.index.values())
        self.assertEqual(ctx["route"], "relation")
        self.assertNotIn("history", ctx)
        opts = decision_schema(ctx)["properties"]["decision"]["anyOf"]
        self.assertEqual(opts[1]["properties"]["arguments"]["required"], ["field"])
        for args in (dict(depth=1,field="rest"),dict(field="fallback_pages"),
                     dict(bindings={"rest":"1"}),dict(field="rest",anchor="7")):
            with self.assertRaises(ValueError):
                validate(ctx,dict(tool="preferences",arguments=args))
        suggestion = self.ctl.propose(self.ctl.revision,ctx,
                                     dict(tool="preferences",arguments=dict(field="rest")),self.index.get)
        self.assertEqual(suggestion.goal.rest, 2)
        self.assertEqual(suggestion.relation_path, ("9","3","2"))
        self.ctl.draft("改成其他版本")
        with self.assertRaises(ValueError):
            self.ctl.confirm(suggestion)

    def test_sorting_does_not_grant(self):
        q = "有加页授权就优先大谱表，否则优先省纸"
        self.assertEqual(self.local(q).goal.priority, "大谱表")
        self.ctl.rule("撤销备用页数")
        self.ctl.confirm(self.local(q))
        self.assertEqual(self.ctl.state.goal.priority, "省纸")
        self.assertIsNone(self.ctl.state.grant)

    def test_api_constrains_implicit_relation_to_field(self):
        import json
        from score_parts.ai_service import layout_action, LayoutActionRequest
        ctx = model_context("换纸前的缓冲沿用#9上两级的设置", self.index.values())
        payload = LayoutActionRequest(context=json.dumps(ctx), preferences=True)
        with patch.dict("os.environ", OPENAI_API_KEY="mock", OPENAI_MODEL="mock"), \
                patch("score_parts.ai_service._reserve"), patch("score_parts.ai_service._record_layout_call"), \
                patch("openai.OpenAI") as api:
            create = api.return_value.responses.create
            create.return_value.output_text = json.dumps(dict(decision=dict(tool="preferences",
                                                                           arguments=dict(field="rest"))))
            create.return_value.usage = None
            result = layout_action(payload, "Bearer mock")
            fmt = create.call_args.kwargs["text"]["format"]
            self.assertTrue(fmt["strict"])
            self.assertEqual(fmt["schema"], decision_schema(ctx))
            self.assertEqual(validate(ctx, result), {"field":"rest"})

    def test_desktop_both_entry_points_and_modified_hop(self):
        from PySide6.QtWidgets import QApplication, QMessageBox
        from score_parts.layout_dialog import LayoutDialog, Search
        app = QApplication.instance() or QApplication(["test","-platform","offscreen"])
        with TemporaryDirectory() as temp, patch.object(Search,"start"), \
                patch.object(QMessageBox,"question",return_value=QMessageBox.Yes) as question:
            root = Path(temp)
            score = {}
            parts = []
            for i in range(4):
                part = dict(id="P", name="test", file=f"{i}.pdf", pages=1, layout_preferences={"pages":i+1})
                (root/part["file"]).write_bytes(bytes([i]))
                if parts:
                    record(score,root,parts[-1],part)
                parts.append(part)
            anchor = next(references(score,"P"))["event"]
            dlg = LayoutDialog(None,root/"tmp",None,score,parts[-1])
            for callback in (dlg.update_preferences,dlg.parse_ai):
                dlg.feedback.setText(f"页数按#{anchor}上两级")
                callback()
                self.assertEqual(dlg.preferences().pages,2)
                self.assertIn("父版路径",question.call_args.args[2])
            (root/"2.pdf").write_bytes(b"invalid")
            dlg.feedback.setText(f"页数取#{anchor}的父版的父版")
            dlg.parse_ai()
            self.assertIn("PDF",dlg.status.text())
            self.assertEqual(question.call_count,2)
            dlg.close()

