import unittest
from score_parts.layout_router import local_request, model_context, validate


class RouterTest(unittest.TestCase):
    def setUp(self):
        self.refs=[dict(event=str(i),requests=["保存为"+name+"版"],
                        preferences=dict(pages=3,staff=6.17,fallback_pages=4))
                   for i,name in enumerate(["排练","舞台","校样"],1)]

    def action(self,ctx,**args):
        return validate(ctx,dict(tool="preferences",arguments=args))

    def test_local(self):
        for text in ["最多三页","如果三页排不下，允许四页","撤销加页授权","谱表最低6.17毫米","省纸优先"]:
            self.assertTrue(local_request(text),text)
        self.assertFalse(local_request("排练版的页数"))

    def test_isolation(self):
        ctx=model_context("让演奏者更容易看清",self.refs)
        self.assertNotIn("history",ctx)
        for arg in [dict(bindings={"staff":"1"}),dict(fallback_pages=3),dict(pages=4),dict(focus=1)]:
            with self.assertRaises(ValueError):
                self.action(ctx,**arg)

    def test_combine(self):
        ctx=model_context("页数照排练版，五线谱高度跟舞台版，尽量少用纸",self.refs)
        self.assertEqual(len(ctx["history"]),2)
        self.assertNotIn("6.17",str(ctx))
        self.assertEqual(self.action(ctx,bindings={"pages":"1","staff":"2"})["priority"],"省纸")
        for b in [{"pages":"1"},{"pages":"1","staff":"3"}]:
            with self.assertRaises(ValueError):
                self.action(ctx,bindings=b)

    def test_duplicate(self):
        with self.assertRaises(ValueError):
            model_context("排练版页数",self.refs+[dict(self.refs[0],event="7")])

    def test_focus(self):
        plain=model_context("调整第2页后的翻页",[])
        with self.assertRaises(ValueError):
            self.action(plain,focus=2,reference_event="1")
        ctx=model_context("舞台版第2页之后的翻页",self.refs)
        with self.assertRaises(ValueError):
            self.action(ctx,focus=2)
        self.assertEqual(self.action(ctx,reference_event="2",focus=2)["focus"],2)

