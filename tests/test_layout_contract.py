import unittest
import json
from unittest.mock import patch
from score_parts.layout_router import decide
from score_parts.layout_router import decode_action, decision_schema, normalize, validate


class Contract(unittest.TestCase):
    ctx=dict(route="bindings",fields=["pages","staff"],history=[
        dict(event="3",fields=["pages"]),dict(event="15",fields=["staff"])])
    good=dict(pages="3",staff="15")

    def test_equivalence(self):
        a=dict(tool="preferences",arguments=self.good)
        b=dict(tool="preferences",arguments=dict(bindings=self.good))
        self.assertEqual(normalize(self.ctx,a),b)
        self.assertEqual(normalize(self.ctx,b),b)
        self.assertEqual(validate(self.ctx,a),validate(self.ctx,b))

    def test_rejections(self):
        for bad in (dict(pages="3"),dict(pages=3,staff="15"),dict(pages="15",staff="3"),
                    dict(self.good,bindings=self.good),dict(self.good,fallback_pages=5)):
            with self.assertRaises(ValueError):
                normalize(self.ctx,dict(tool="preferences",arguments=bad))
        with self.assertRaises(ValueError):
            decode_action('{"args":{"staff":"15","staff":"3"}}')

    def test_schema_filter(self):
        branch=decision_schema(self.ctx)["properties"]["decision"]["anyOf"][1]
        fields=branch["properties"]["arguments"]["properties"]["bindings"]
        self.assertFalse(fields["additionalProperties"])
        self.assertEqual(fields["properties"]["staff"]["enum"],["15"])
        self.assertEqual(fields["properties"]["pages"]["enum"],["3"])

    def test_bounded(self):
        calls=[]
        def bad(ctx):
            calls.append(ctx)
            return dict(tool="preferences",arguments={"bindings":{"pages":"3"}})
        with self.assertRaises(ValueError):
            decide(self.ctx,bad)
        self.assertEqual(len(calls),2)
        self.assertIn("correction",calls[-1])
        clarify=dict(tool="clarify",arguments=dict(message="请指定版本"))
        self.assertEqual(decide(self.ctx,lambda ctx:clarify),clarify)

    def test_reused_source(self):
        ctx=dict(route="bindings",request="甲版页数，乙版谱表下限",fields=["pages","staff"],
                 history=[dict(event=i,names=[n],fields=["pages","staff"]) for i,n in [("3","甲"),("15","乙")]])
        actions=iter([dict(tool="preferences",arguments=dict(pages="3",staff="3")),
                      dict(tool="preferences",arguments=self.good)])
        self.assertEqual(decide(ctx,lambda _:next(actions))["arguments"]["bindings"],self.good)

    def test_api_contract(self):
        from score_parts.ai_service import layout_action, LayoutActionRequest
        payload=LayoutActionRequest(context=json.dumps(self.ctx),preferences=True)
        with patch.dict("os.environ",OPENAI_API_KEY="mock",OPENAI_MODEL="mock"), \
                patch("score_parts.ai_service._reserve"),patch("score_parts.ai_service._record_layout_call"), \
                patch("openai.OpenAI") as api:
            create=api.return_value.responses.create
            create.return_value.output_text=json.dumps(dict(decision=dict(tool="preferences",
                                                        arguments=dict(bindings=self.good))))
            create.return_value.usage=None
            result=layout_action(payload,"Bearer mock")
            self.assertTrue(create.call_args.kwargs["text"]["format"]["strict"])
            self.assertEqual(validate(self.ctx,result),dict(bindings=self.good))

