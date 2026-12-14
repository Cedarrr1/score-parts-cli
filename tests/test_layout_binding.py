import unittest
from score_parts.layout_task import bind
from score_parts.multi_layout import best_pages


class BindingTest(unittest.TestCase):
    ref=dict(event="12",requests=["保存为排练版"],candidate={"pages":3},
             preferences={"pages":3,"fallback_pages":4})

    def test_duplicate(self):
        with self.assertRaises(ValueError):
            bind("回到排练版",[self.ref,dict(self.ref,event="14")])

    def test_restore(self):
        self.assertEqual(bind("恢复#12",[self.ref]).preferences.fallback_pages,0)

    def test_focus(self):
        with self.assertRaises(ValueError):
            bind("只改排练版第3页之后的翻页，其他页界锁定",[self.ref])

    def test_capacity(self):
        pages=[[[1],[2]],[[3],[4]]]
        self.assertEqual(best_pages(pages,{}),[[3]])
        self.assertEqual(len(best_pages(pages,{},extra=1)),3)

