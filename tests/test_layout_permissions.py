import unittest
from unittest.mock import patch
from score_parts.layout_task import Preferences, FieldHistory, PageGrant, GoalSession


class Permissions(unittest.TestCase):
    def test_stale_grant(self):
        goal = Preferences(pages=2,fallback_pages=3)
        rows = [dict(pages=3,staff_mm=6,rest=1)]
        for permission in (None,PageGrant(1,3,"old"),PageGrant(2,4,"old")):
            self.assertFalse(GoalSession(goal,permission).solve(rows,complete=True)[0])
        self.assertTrue(GoalSession(goal,PageGrant(2,3,"ok")).solve(rows,complete=True)[0])

    def test_field_undo(self):
        history=FieldHistory(Preferences())
        history.record(Preferences(staff=5),{"staff":"3"})
        goal=Preferences(staff=6,rest=2)
        history.record(goal,{"staff":"7"})
        self.assertEqual(history.undo("谱表高度",goal),Preferences(staff=5,rest=2))
        self.assertEqual(history.bindings(),{"staff":"3"})

    def test_dialog(self):
        from PySide6.QtWidgets import QApplication
        from score_parts.layout_dialog import LayoutDialog, Search
        app=QApplication.instance() or QApplication(["test","-platform","offscreen"])
        with patch.object(Search,"start"):
            dlg=LayoutDialog(None,None,None,{},dict(name="test",id="P1"))
            dlg.failures=[]
            dlg.rows=[dict(pages=3,staff_mm=6,rest=1,part={"layout_metrics":{"pdf_sha256":"hash"}})]
            dlg.fields["pages"].setValue(1)
            dlg.fields["pages"].setValue(2)
            dlg.fields["fallback_pages"].setValue(3)
            self.assertTrue(dlg.adopt.isEnabled())
            dlg.fields["rest"].setValue(1)
            dlg.feedback.setText("只撤销页数修改")
            dlg.update_preferences()
            self.assertEqual(dlg.preferences(),Preferences(pages=1,rest=1))
            self.assertFalse(dlg.adopt.isEnabled())
            self.assertIsNone(dlg.grant)
            dlg.close()

