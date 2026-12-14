import unittest
from score_parts.layout_task import GoalSession, Preferences


class SessionTest(unittest.TestCase):
    def test_pause_then_recover(self):
        s=GoalSession(Preferences(pages=2))
        refs={"5":{"preferences":{"pages":3,"staff":7}},
              "11":{"preferences":{"staff":5,"fallback_pages":6}}}
        rows=[dict(pages=2,staff_mm=6,rest=2)]
        with self.assertRaises(ValueError):
            s.apply("组合",{},{"pages":"5","staff":"404"},refs)
        self.assertEqual(s.goal.pages,2)
        self.assertFalse(s.solve(rows,complete=True)[0])
        s.apply("组合",{},{"pages":"5","staff":"11"},refs)
        self.assertEqual(s.goal,Preferences(pages=3,staff=5))
        self.assertTrue(s.solve(rows,complete=True)[0])

    def test_grant(self):
        s=GoalSession(Preferences(pages=2))
        s.route("如果2页排不下，允许3页",{})
        self.assertEqual(s.grant.limit,3)
        s.route("撤销加页授权",{})
        self.assertIsNone(s.grant)
        with self.assertRaises(ValueError):
            s.apply("继承",{"fallback_pages":3},{"staff":"1"},{"1":{"preferences":{"staff":6}}})

    def test_conflicting_sources(self):
        s=GoalSession(Preferences())
        with self.assertRaises(ValueError):
            s.apply("组合",{"pages":4},{"pages":"1"},{"1":{"preferences":{"pages":3}}})

