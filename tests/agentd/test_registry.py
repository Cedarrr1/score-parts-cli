"""Gateway tests: fail-closed permissions, validation, receipts, state rules."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from score_parts.agentd.contracts import (
    Artifact,
    ContractError,
    Evidence,
    StateSnapshot,
    digest_file,
)
from score_parts.agentd.runtime.session import Session
from score_parts.agentd.tools._registry import (
    Registry,
    ToolError,
    ToolResult,
    ToolSpec,
    ToolUnavailable,
    build_default_registry,
    validate_params,
)

HEX_A = "a" * 64
HEX_B = "b" * 64


def _evidence(locator: str = "x") -> Evidence:
    return Evidence(source="test", locator=locator, claim="test evidence", digest=HEX_A)


class RegistryTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="agentd-registry-")
        self.root = Path(self._tmp.name)
        self.session = Session(self.root / "session", create=True)
        self.registry = Registry()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def add(self, name: str, handler, **kwargs) -> ToolSpec:
        schema = kwargs.pop("input_schema", {"type": "object", "properties": {},
                                             "additionalProperties": False})
        spec = ToolSpec(name=name, version="1.0", kind=kwargs.pop("kind", "read"),
                        description=name, input_schema=schema, handler=handler, **kwargs)
        self.registry.register(spec)
        return spec


class FailClosedTest(RegistryTestBase):
    def test_unknown_tool_becomes_receipt(self) -> None:
        envelope = self.registry.call("nope", {}, session=self.session)
        self.assertFalse(envelope.ok)
        self.assertEqual(envelope.error["type"], "UnknownTool")
        self.assertEqual(envelope.seq, 1)
        self.assertEqual(len(self.session.read_journal()), 1)

    def test_unavailable_tool(self) -> None:
        self.add("future", lambda ctx, p: ToolResult(result={}, evidence=[_evidence()]),
                 available=False)
        envelope = self.registry.call("future", {}, session=self.session)
        self.assertFalse(envelope.ok)
        self.assertEqual(envelope.error["type"], "ToolUnavailable")

    def test_operator_only_rejects_agent(self) -> None:
        self.add("inspect_score", lambda ctx, p: ToolResult(result={}, evidence=[_evidence()]),
                 operator_only=True)
        envelope = self.registry.call("inspect_score", {}, session=self.session, actor="agent")
        self.assertFalse(envelope.ok)
        self.assertEqual(envelope.error["type"], "PermissionDenied")

    def test_invalid_params(self) -> None:
        schema = {"type": "object", "properties": {"n": {"type": "integer", "minimum": 1}},
                  "required": ["n"], "additionalProperties": False}
        self.add("needs_int", lambda ctx, p: ToolResult(result={"n": p["n"]},
                                                        evidence=[_evidence()]),
                 input_schema=schema)
        envelope = self.registry.call("needs_int", {"n": "x"}, session=self.session)
        self.assertFalse(envelope.ok)
        self.assertEqual(envelope.error["type"], "ContractError")

    def test_approval_required(self) -> None:
        self.add("adopt_candidate",
                 lambda ctx, p: ToolResult(result={}, evidence=[_evidence()]),
                 kind="approve", requires_approval=True)
        envelope = self.registry.call("adopt_candidate", {}, session=self.session)
        self.assertFalse(envelope.ok)
        self.assertEqual(envelope.error["type"], "ApprovalRequired")

    def test_write_state_conflict(self) -> None:
        def handler(ctx, params):
            (ctx.session.root / "written.txt").write_text("x", encoding="utf-8")
            return ToolResult(result={"ok": True}, evidence=[_evidence()])

        self.add("writer", handler, kind="write")
        envelope = self.registry.call("writer", {}, session=self.session,
                                      expected_state="0" * 64)
        self.assertFalse(envelope.ok)
        self.assertEqual(envelope.error["type"], "StateConflict")
        self.assertFalse((self.session.root / "written.txt").exists())


class ResultValidationTest(RegistryTestBase):
    def test_empty_evidence_rejected(self) -> None:
        self.add("empty", lambda ctx, p: ToolResult(result={}, evidence=[]))
        envelope = self.registry.call("empty", {}, session=self.session)
        self.assertFalse(envelope.ok)
        self.assertIn("证据", envelope.error["message"])

    def test_artifact_hash_drift_rejected(self) -> None:
        path = self.root / "artifact.bin"
        path.write_bytes(b"before")
        stale_digest = digest_file(path)

        def handler(ctx, params):
            path.write_bytes(b"after")
            return ToolResult(result={}, evidence=[_evidence()],
                              artifacts=[Artifact(path=str(path), sha256=stale_digest, bytes=6)])

        self.add("artifact", handler)
        envelope = self.registry.call("artifact", {}, session=self.session)
        self.assertFalse(envelope.ok)
        self.assertIn("artifact", envelope.error["message"].lower())

    def test_read_tool_must_not_change_state(self) -> None:
        def handler(ctx, params):
            (ctx.session.root / "leak.txt").write_text("x", encoding="utf-8")
            return ToolResult(result={}, evidence=[_evidence()])

        self.add("leaky", handler)
        envelope = self.registry.call("leaky", {}, session=self.session)
        self.assertFalse(envelope.ok)
        self.assertIn("只读工具", envelope.error["message"])

    def test_handler_exception_becomes_error_receipt(self) -> None:
        def handler(ctx, params):
            raise ToolError("内部失败")

        self.add("broken", handler)
        envelope = self.registry.call("broken", {}, session=self.session)
        self.assertFalse(envelope.ok)
        self.assertIn("内部失败", envelope.error["message"])
        self.assertEqual(len(self.session.read_journal()), 1)


class ParamsValidationTest(unittest.TestCase):
    def test_existing_file_normalised(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "a.txt"
            path.write_text("x", encoding="utf-8")
            with self.assertRaises(ContractError):
                validate_params({"type": "object", "properties": {},
                                 "additionalProperties": False}, {"extra": 1})
            schema = {"type": "object", "properties": {"f": {"type": "string",
                                                             "format": "existing_file"}},
                      "required": ["f"], "additionalProperties": False}
            normalized = validate_params(schema, {"f": str(path)})
            self.assertEqual(Path(normalized["f"]), path.resolve())

    def test_missing_file_rejected(self) -> None:
        schema = {"type": "object", "properties": {"f": {"type": "string",
                                                         "format": "existing_file"}},
                  "required": ["f"], "additionalProperties": False}
        with self.assertRaises(ContractError):
            validate_params(schema, {"f": "definitely-missing-file.musicxml"})


class DefaultRegistryTest(unittest.TestCase):
    def test_expected_tools_registered(self) -> None:
        registry = build_default_registry()
        names = set(registry.names())
        self.assertTrue({"inspect_score", "analyze_boundaries", "check_layout"} <= names)
        self.assertTrue({"first_layout", "render_candidate", "revert"} <= names)
        self.assertTrue({"extract_batch", "render_layout_candidate"} <= names)
        self.assertTrue({"adopt_candidate", "bundle_delivery", "record_signoff"} <= names)
        for name in ("first_layout", "render_candidate", "revert",
                     "extract_batch", "render_layout_candidate"):
            spec = registry.get(name)
            self.assertTrue(spec.available)
            self.assertEqual(spec.kind, "write")
            self.assertFalse(spec.requires_approval)
        for name in ("adopt_candidate", "bundle_delivery"):
            spec = registry.get(name)
            self.assertTrue(spec.available)
            self.assertEqual(spec.kind, "approve")
            self.assertTrue(spec.requires_approval)
        signoff = registry.get("record_signoff")
        self.assertTrue(signoff.available)
        self.assertEqual(signoff.kind, "approve")
        self.assertFalse(signoff.requires_approval)
        self.assertTrue(signoff.operator_only)
        self.assertTrue(registry.get("import_score").operator_only)

    def test_read_only_tools_available(self) -> None:
        registry = build_default_registry()
        for name in ("inspect_score", "analyze_boundaries", "check_layout"):
            spec = registry.get(name)
            self.assertTrue(spec.available)
            self.assertTrue(spec.operator_only)


if __name__ == "__main__":
    unittest.main()
