import unittest
from xml.etree.ElementTree import Element
from score_parts.multi_layout import local_reflow


class Reflow(unittest.TestCase):
    def setUp(self):
        self.pages = [[[1,2],[3,4],[5,6]],[[7,8],[9,10],[11,12]],[[13,14]]]
        self.measures = [Element("measure") for _ in range(14)]

    def test_locked(self):
        plans=list(local_reflow(self.pages,1,self.measures,{6:3},minimum=2))
        self.assertTrue(plans)
        self.assertLessEqual(len(plans),3)
        for plan in plans:
            self.assertEqual(plan["page_breaks"],[6,13])
            breaks=plan["system_breaks"]
            self.assertEqual(breaks,sorted(set(breaks)))
            self.assertEqual(len(breaks),6)
            self.assertEqual(breaks[0],3)
            self.assertEqual(breaks[-2:],[11,13])
            self.assertEqual(breaks[2],6)

    def test_unknown(self):
        self.assertFalse(list(local_reflow(self.pages,1,self.measures,{},minimum=1)))
        with self.assertRaises(ValueError):
            list(local_reflow(self.pages,0,self.measures,{}))

