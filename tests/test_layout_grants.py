import unittest

from score_parts.layout_preferences import Preferences, resolve
from score_parts.layout_task import historical_preferences, model_goal, bind


class GrantTest(unittest.TestCase):
    def setUp(self):
        self.goal = Preferences(pages=3, staff=5).update("如果三页排不下，允许四页")
        self.rows = [dict(pages=3, staff_mm=4, rest=2), dict(pages=4, staff_mm=5, rest=2)]

    def test_conditional_then_revoke(self):
        goal = model_goal(self.goal, "省纸优先", {"priority":"省纸"})
        self.assertFalse(resolve(self.rows, goal, complete=False)[0])
        self.assertEqual(resolve(self.rows, goal, complete=True)[0], self.rows[1:])
        revoked = goal.update("撤销加页授权")
        self.assertEqual(revoked.staff, 5)
        self.assertFalse(resolve(self.rows, revoked, complete=True)[0])
        with self.assertRaises(ValueError):
            model_goal(revoked, "参考旧版", {"fallback_pages":4})

    def test_primary(self):
        self.rows[0]["staff_mm"] = 5
        self.assertEqual(resolve(self.rows, self.goal, complete=True)[0], self.rows[:1])

    def test_model_cannot_turn_permission_into_cap(self):
        off = self.goal.update("撤销加页授权")
        self.assertEqual(model_goal(off,"三页排不下允许四页",{"pages":4}),self.goal)
        with self.assertRaises(ValueError):
            model_goal(off,"参考旧版",{"pages":4})

    def test_changed_scope(self):
        self.assertFalse(model_goal(self.goal,"最多两页",{"pages":2}).fallback_pages)
        self.assertFalse(model_goal(self.goal,"之前的",{},historical=True).fallback_pages)
        self.assertFalse(historical_preferences(vars(self.goal)).fallback_pages)

    def test_regrant(self):
        off = self.goal.update("取消备用页数")
        grant = model_goal(off,"三页排不下允许四页",{"fallback_pages":4})
        self.assertEqual(grant, self.goal)
        ref = dict(event="12",requests=["保存为青松版"],preferences=vars(self.goal))
        task = bind("继承青松版全部限制，选最省纸的",[ref])
        self.assertEqual(task.events,("12",))
        self.assertFalse(task.preferences.fallback_pages)

