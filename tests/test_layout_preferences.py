import unittest

from score_parts.layout_preferences import Preferences, explain_conflict, select, resolve
from score_parts.multi_layout import best_pages, paginate


class PreferenceTests(unittest.TestCase):
    def test_k_best_matches_enumeration(self):
        from itertools import combinations
        pages = [[[1],[2],[3]], [[4],[5]], [[6]]]
        rests = {2: 1, 3: 3, 4: 0, 5: 1, 6: 2}
        costs = []
        for a,b in combinations(range(2,7),2):
            lengths = (a-1,b-a,7-b)
            if max(lengths) <= 3:
                penalty = sum(max(0,2-rests[x])**2 for x in (a,b))
                costs.append((penalty, sum((n-2)**2 for n in lengths),
                              int(a!=4)+int(b!=6), [a,b]))
        self.assertEqual(best_pages(pages, rests), [x[-1] for x in sorted(costs)[:3]])
        self.assertEqual(best_pages(pages, rests, focus=1, minimum=2), [[3,6]])
        self.assertEqual(best_pages(pages, {}, minimum=1), [])
        with self.assertRaises(ValueError):
            best_pages(pages, rests, focus=3)

    def test_pagination(self):
        pages = [[[1], [2], [3]], [[4]]]
        self.assertEqual(paginate(pages, {2: 0, 3: 2, 4: 0}), [3])
        self.assertEqual(paginate(pages, {2: 0, 3: None, 4: 2}), [4])

    def test_authorization(self):
        relative = Preferences().update("最多多一页，不要再缩小谱表", self.rows[0])
        self.assertEqual((relative.pages, relative.staff), (5, 4.63))
        pref = Preferences().update("如果四页排不下，可以五页")
        self.assertEqual(resolve(self.rows, pref, complete=True)[0], self.rows[:1])
        pref = pref.update("谱表至少5mm")
        self.assertFalse(resolve(self.rows, pref, complete=False)[0])
        self.assertEqual(resolve(self.rows, pref, complete=True)[0], self.rows[1:2])
        unknown = Preferences(rest=1, pages=4, fallback_pages=5)
        self.assertFalse(resolve(self.rows, unknown, complete=True)[0])
        self.assertEqual(pref.update("最多六页").fallback_pages, 0)

    def test_preferences(self):
        pref = Preferences().update("谱表至少5mm，最好5.4mm，翻页优先，其次省纸")
        self.assertEqual((pref.staff, pref.preferred_staff, pref.secondary), (5,5.4,"省纸"))
        self.assertEqual(select(self.rows,pref)[0], self.rows[2])

    rows = [dict(pages=4, staff_mm=4.63, rest=None),
            dict(pages=5, staff_mm=5.02, rest=2),
            dict(pages=6, staff_mm=5.4, rest=0),
            dict(pages=7, staff_mm=4, rest=0)]

    def test_conflict_and_relaxation(self):
        pref = Preferences().update("最多四页，谱表至少5mm")
        self.assertFalse(select(self.rows, pref))
        self.assertIn("5页", explain_conflict(self.rows, pref))
        relaxed = pref.update("可以放宽到五页")
        self.assertEqual(relaxed.staff, 5)
        self.assertEqual(select(self.rows, relaxed), self.rows[1:2])

    def test_turn_evidence(self):
        pref = Preferences().update("翻页至少2秒")
        self.assertEqual(select(self.rows, pref), self.rows[1:2])
        self.assertTrue(select([dict(pages=1, staff_mm=5, rest=None)], pref))

    def test_priority(self):
        for request, index in (("省纸", 0), ("大谱表", 2), ("翻页优先", 1)):
            self.assertEqual(select(self.rows, Preferences().update(request))[0], self.rows[index])

    def test_clarification(self):
        for request in ("第二页", "不要超过5mm", "至少三页", "最多4页或者5页"):
            with self.assertRaises(ValueError):
                Preferences().update(request)

    def test_model_patch(self):
        pref = Preferences(staff=5)
        self.assertEqual(pref.propose(dict(tool="preferences", arguments={"pages": 4})),
                         Preferences(pages=4, staff=5))
        for args in ({"pages": True}, {"rest": float("nan")}, {"path": "book.pdf"}, {"pages": -1}):
            with self.assertRaises(ValueError):
                pref.propose(dict(tool="preferences", arguments=args))
        with self.assertRaisesRegex(ValueError, "允许加页"):
            pref.propose(dict(tool="clarify", arguments={"message": "允许加页吗？"}))

