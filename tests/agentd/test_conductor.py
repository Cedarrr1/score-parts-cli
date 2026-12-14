"""Conductor tests: native loop, LangGraph backend, stop rules and approvals."""

from __future__ import annotations

import shutil
import unittest
from pathlib import Path

from score_parts.agentd.conductor import (
    STOP_APPROVAL,
    STOP_FINISHED,
    STOP_NO_PROGRESS,
    ConductorConfig,
    Decision,
    NativeConductor,
    ScriptedPolicy,
)
from score_parts.agentd.contracts import approval
from score_parts.agentd.runtime.session import Session
from score_parts.agentd.runtime.workspace import CaseStore
from score_parts.agentd.tools._registry import build_default_registry

try:  # works for both `discover -s tests` and `-s tests/agentd`
    from .helpers import TempFixture
except ImportError:  # pragma: no cover
    from helpers import TempFixture  # type: ignore[no-redef]

try:
    from score_parts.agentd.adapters.langgraph_conductor import LangGraphConductor

    LANGGRAPH_AVAILABLE = True
except Exception:  # pragma: no cover - optional dependency
    LangGraphConductor = None  # type: ignore[assignment]
    LANGGRAPH_AVAILABLE = False


class ConductorTestBase(TempFixture):
    def setUp(self) -> None:
        self.work = Path(self.make_session_dir(f"conductor-{self._testMethodName}"))
        self.work.mkdir(parents=True, exist_ok=True)
        self.batch_dir = self.work / "batch"
        shutil.copytree(self.batch_dir_source, self.batch_dir)
        self.session = Session(self.work / "session", create=True)
        self.registry = build_default_registry()
        self.store = CaseStore(self.session)
        self.entry = self.store.attach_batch(self.batch_dir, source=self.source)
        self.batch_id = str(self.entry["batch_id"])
        self.part = str(self.entry["parts"][0]["id"])

    @property
    def batch_dir_source(self) -> Path:
        return type(self).batch_dir

    def params_render(self) -> dict:
        return {
            "batch_id": self.batch_id,
            "part": self.part,
            "page": 1,
            "break_before": 75,
        }

    def params_discard(self) -> dict:
        return {"batch_id": self.batch_id, "part": self.part}

    def params_adopt(self) -> dict:
        return {"batch_id": self.batch_id, "part": self.part}

    def make_candidate(self) -> None:
        envelope = self.registry.call(
            "render_candidate", self.params_render(), session=self.session, actor="operator"
        )
        self.assertTrue(envelope.ok, envelope.error)

    def journal_tools(self) -> list[str]:
        return [str(row["tool"]) for row in self.session.read_journal()]


class NativeConductorTest(ConductorTestBase):
    def test_happy_path_renders_then_discards(self) -> None:
        policy = ScriptedPolicy(
            [
                Decision.call("render_candidate", self.params_render()),
                Decision.call("discard_candidate", self.params_discard()),
                Decision.finish_run("完成"),
            ]
        )
        result = NativeConductor(self.registry, self.session, policy).run("归档候选")
        self.assertTrue(result.ok, result.error)
        self.assertEqual(result.stop_reason, STOP_FINISHED)
        self.assertEqual(result.steps, 2)
        self.assertEqual(self.journal_tools(), ["render_candidate", "discard_candidate"])
        self.assertTrue(all(row["ok"] for row in result.observations))
        self.assertTrue(all("params_digest" in row for row in result.observations))
        # The policy saw the full tool surface with schemas.
        self.assertEqual(policy.calls[0]["tools"], len(self.registry.names()))

    def test_no_progress_stops_before_step_limit(self) -> None:
        policy = ScriptedPolicy(
            [
                Decision.call("render_candidate", self.params_render()),
                Decision.call("render_candidate", self.params_render()),
                Decision.call("render_candidate", self.params_render()),
            ]
        )
        result = NativeConductor(
            self.registry,
            self.session,
            policy,
            ConductorConfig(max_steps=6, max_no_progress=2),
        ).run("重复同一步")
        self.assertFalse(result.ok)
        self.assertEqual(result.stop_reason, STOP_NO_PROGRESS)
        self.assertLessEqual(result.steps, 3)

    def test_approval_required_returns_request_then_resumes(self) -> None:
        self.make_candidate()
        params = self.params_adopt()
        policy = ScriptedPolicy([Decision.call("adopt_candidate", params), Decision.finish_run("已采用")])
        conductor = NativeConductor(self.registry, self.session, policy)
        blocked = conductor.run("采用候选")
        self.assertFalse(blocked.ok)
        self.assertEqual(blocked.stop_reason, STOP_APPROVAL)
        self.assertEqual(blocked.approval_request["tool"], "adopt_candidate")

        token = approval.issue_token(
            self.session.approval_key,
            scope="adopt_candidate",
            params=params,
            actor="agent",  # conductor acts as the agent
        ).token
        policy2 = ScriptedPolicy(
            [Decision.call("adopt_candidate", params), Decision.finish_run("已采用")]
        )
        resumed = NativeConductor(self.registry, self.session, policy2).run(
            "采用候选", approve=lambda request: token
        )
        self.assertTrue(resumed.ok, resumed.summary)
        self.assertEqual(resumed.stop_reason, STOP_FINISHED)
        self.assertIn("adopt_candidate", self.journal_tools())


@unittest.skipUnless(LANGGRAPH_AVAILABLE, "langgraph 未安装")
class LangGraphConductorTest(ConductorTestBase):
    def test_happy_path_matches_native_tool_sequence(self) -> None:
        decisions = [
            Decision.call("render_candidate", self.params_render()),
            Decision.call("discard_candidate", self.params_discard()),
            Decision.finish_run("完成"),
        ]
        result = LangGraphConductor(
            self.registry, self.session, ScriptedPolicy(decisions)
        ).run("归档候选")
        self.assertTrue(result.ok, result.summary)
        self.assertEqual(result.stop_reason, STOP_FINISHED)
        self.assertEqual(result.steps, 2)
        self.assertEqual(self.journal_tools(), ["render_candidate", "discard_candidate"])
        self.assertTrue(all(row["ok"] for row in result.observations))

    def test_step_limit_stops(self) -> None:
        decisions = []
        for index, boundary in enumerate((73, 74, 75)):
            params = self.params_render()
            params["break_before"] = boundary
            decisions.append(Decision.call("render_candidate", params))
        result = LangGraphConductor(
            self.registry,
            self.session,
            ScriptedPolicy(decisions),
            ConductorConfig(max_steps=3),
        ).run("无限循环")
        self.assertFalse(result.ok)
        self.assertEqual(result.stop_reason, "step_limit")

    def test_approval_interrupt_and_resume(self) -> None:
        self.make_candidate()
        params = self.params_adopt()
        conductor = LangGraphConductor(
            self.registry,
            self.session,
            ScriptedPolicy([Decision.call("adopt_candidate", params), Decision.finish_run("已采用")]),
        )
        blocked = conductor.run("采用候选")
        self.assertFalse(blocked.ok)
        self.assertEqual(blocked.stop_reason, STOP_APPROVAL)
        self.assertEqual(blocked.approval_request["tool"], "adopt_candidate")
        self.assertTrue(blocked.thread_id)

        token = approval.issue_token(
            self.session.approval_key,
            scope="adopt_candidate",
            params=params,
            actor="agent",
        ).token
        resumed = conductor.resume(token, thread_id=blocked.thread_id)
        self.assertTrue(resumed.ok, resumed.summary)
        self.assertEqual(resumed.stop_reason, STOP_FINISHED)
        self.assertIn("adopt_candidate", self.journal_tools())

    def test_receipts_are_journal_source_of_truth(self) -> None:
        LangGraphConductor(
            self.registry,
            self.session,
            ScriptedPolicy([Decision.finish_run("只读完成")]),
        ).run("无操作")
        self.assertEqual(self.journal_tools(), [])
        self.assertEqual(self.session.state().digest(), self.session.state().digest())


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
