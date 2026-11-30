"""Offline tests for the OpenAI-compatible conductor policy."""

from __future__ import annotations

import json
import unittest
from types import SimpleNamespace

from score_parts.agentd.conductor import (
    STOP_ERROR,
    ConductorConfig,
    Decision,
    NativeConductor,
    PolicyError,
)
from score_parts.agentd.adapters.openai_policy import OpenAIPolicy, parse_decision
from score_parts.agentd.runtime.session import Session
from score_parts.agentd.runtime.workspace import CaseStore
from score_parts.agentd.tools._registry import build_default_registry

try:  # unittest discovery imports modules as top-level names
    from .helpers import TempFixture
except ImportError:  # pragma: no cover - discovery path
    from helpers import TempFixture  # type: ignore[no-redef]


class FakeResponses:
    def __init__(self, text: str) -> None:
        self.text = text
        self.calls: list[dict] = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(output_text=self.text)


class ParseDecisionTest(unittest.TestCase):
    def test_tool_decision(self) -> None:
        decision = parse_decision(
            '{"action":"tool","tool":"inspect_score","params":{"batch":"x"},"rationale":"看页数"}'
        )
        self.assertFalse(decision.finish)
        self.assertEqual(decision.tool, "inspect_score")
        self.assertEqual(decision.params, {"batch": "x"})
        self.assertEqual(decision.rationale, "看页数")

    def test_fenced_json_and_finish(self) -> None:
        decision = parse_decision('```json\n{"action":"finish","summary":"已完成"}\n```')
        self.assertTrue(decision.finish)
        self.assertEqual(decision.summary, "已完成")

    def test_invalid_json_and_shape(self) -> None:
        with self.assertRaises(PolicyError):
            parse_decision("not json")
        with self.assertRaises(PolicyError):
            parse_decision('{"action":"tool","tool":""}')
        with self.assertRaises(PolicyError):
            parse_decision('{"action":"tool","tool":"x","params":[]}')
        with self.assertRaises(PolicyError):
            parse_decision('{"action":"dance"}')


class OpenAIPolicyTest(TempFixture):
    def setUp(self) -> None:
        super().setUp()
        self.session = Session(self.make_session_dir("openai-policy"), create=True)
        self.registry = build_default_registry()
        self.store = CaseStore(self.session)
        self.store.attach_batch(self.batch_dir, source=self.source)

    def test_prompt_contains_goal_tools_and_observations(self) -> None:
        responses = FakeResponses(
            '{"action":"finish","summary":"ok"}'
        )
        policy = OpenAIPolicy(client=SimpleNamespace(responses=responses), model="test-model")
        self.registry.call("inspect_score", {"batch": str(self.batch_dir)},
                           session=self.session, actor="operator")
        conductor = NativeConductor(self.registry, self.session, policy)
        result = conductor.run("检查页数", on_observation=lambda row: None)
        self.assertEqual(result.stop_reason, "finished")
        call = responses.calls[0]
        self.assertEqual(call["model"], "test-model")
        self.assertFalse(call["store"])
        user = json.loads(call["input"][1]["content"])
        self.assertEqual(user["goal"], "检查页数")
        self.assertEqual(user["step"], 1)
        self.assertTrue(any(tool["name"] == "inspect_score" for tool in user["tools"]))
        self.assertTrue(any(t["name"] == "inspect_score" for t in self.registry.describe(include_schema=True)))
        self.assertIn("input_schema", user["tools"][0])

    def test_policy_error_stops_run(self) -> None:
        responses = FakeResponses("这不是 JSON")
        policy = OpenAIPolicy(client=SimpleNamespace(responses=responses))
        conductor = NativeConductor(self.registry, self.session, policy)
        result = conductor.run("触发解析错误")
        self.assertFalse(result.ok)
        self.assertEqual(result.stop_reason, STOP_ERROR)
        self.assertIn("JSON", result.error or "")

    def test_client_exception_becomes_policy_error(self) -> None:
        class Boom:
            def create(self, **kwargs):
                raise RuntimeError("network down")

        policy = OpenAIPolicy(client=SimpleNamespace(responses=Boom()))
        with self.assertRaises(PolicyError):
            policy.decide(goal="x", tools=[], observations=[], step=1)

    def test_from_env_without_key_fails_closed(self) -> None:
        import os

        saved = os.environ.pop("OPENAI_API_KEY", None)
        try:
            with self.assertRaises(PolicyError):
                OpenAIPolicy.from_env()
        finally:
            if saved is not None:
                os.environ["OPENAI_API_KEY"] = saved


if __name__ == "__main__":
    unittest.main()
