"""Desktop bridge: route the existing UI actions through the agentd gateway.

The desktop keeps its pages, dialogs and previews; only the *state changes* go
through agentd write/approve tools, so every adoption, sign-off, bundle and
rollback has a receipt, an approval token and a byte-exact undo record.

A session lives inside the batch directory (``<batch>/`` holds ``session.json``,
``journal.jsonl``, ``case/``, ``receipts/`` ...).  That keeps the audit trail
next to the files it describes and makes the optimistic state snapshot cover
the delivered PDFs.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .contracts import approval
from .contracts.envelope import ContractError, Envelope
from .runtime.session import Session
from .runtime.workspace import CaseStore, WorkspaceError
from .tools._registry import build_default_registry

UNDO_INDEX = "undo-index.json"
_UNDOABLE_TOOLS = {
    "render_layout_candidate", "render_candidate", "adopt_candidate",
    "discard_candidate",
}


class BridgeError(RuntimeError):
    """A desktop-triggered agentd call failed (the receipt is still written)."""


class AgentdBridge:
    """One batch <-> one agentd session; thin, operator-only facade."""

    def __init__(self, session_root: str | Path, *, batch_dir: str | Path | None = None,
                 case_id: str | None = None, registry=None) -> None:
        self.session = Session(session_root, create=True, case_id=case_id)
        self.case = CaseStore(self.session)
        self.registry = registry or build_default_registry()
        self.batch_dir: Path | None = None
        if batch_dir is not None:
            self.attach(batch_dir)

    # -- lifecycle ------------------------------------------------------
    @classmethod
    def for_batch(cls, batch_dir: str | Path) -> "AgentdBridge":
        """Attach to an existing batch; the session lives inside the batch."""

        directory = Path(batch_dir).expanduser().resolve()
        return cls(directory, batch_dir=directory, case_id=directory.name)

    @classmethod
    def for_output(cls, output_root: str | Path) -> "AgentdBridge":
        """Create a fresh generation session under an output directory."""

        from datetime import datetime, timezone

        root = Path(output_root).expanduser().resolve()
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        return cls(root / ".agentd" / f"session-{stamp}", case_id=None)

    def attach(self, batch_dir: str | Path, *, source: str | Path | None = None) -> dict[str, Any]:
        directory = Path(batch_dir).expanduser().resolve()
        record = self.case.attach_batch(directory, source=source)
        self.batch_dir = directory
        return record

    # -- gateway --------------------------------------------------------
    def call(self, tool: str, params: dict[str, Any], *, approve: bool = False,
             actor: str = "operator", expected_state: str | None = None) -> Envelope:
        token = None
        if approve:
            token = approval.issue_token(
                self.session.approval_key, scope=tool, params=params
            ).token
        envelope = self.registry.call(
            tool,
            dict(params),
            session=self.session,
            approval_token=token,
            actor=actor,
            expected_state=expected_state,
        )
        if not envelope.ok:
            message = (envelope.error or {}).get("message") or "工具调用失败"
            raise BridgeError(f"{tool}: {message}")
        return envelope

    def state(self) -> str:
        return self.session.current_state_digest()

    # -- generation -----------------------------------------------------
    def generate(self, sources: list[str | Path], *, output_root: str | Path,
                 selected: dict[str, list[str]] | None = None, scale: int = 70,
                 filename_pattern: str = "{title} - {part}") -> dict[str, Any]:
        chosen = {
            str(Path(key).expanduser().resolve()): [str(part) for part in value]
            for key, value in (selected or {}).items()
        }
        items = []
        for source in sources:
            resolved = Path(source).expanduser().resolve()
            entry = self.case.import_score(resolved)
            items.append({"score_id": entry["score_id"], "parts": chosen.get(str(resolved), [])})
        result = self.call("extract_batch", {
            "scores": items,
            "output_root": str(Path(output_root).expanduser().resolve()),
            "scale": int(scale),
            "filename_pattern": filename_pattern,
        })
        batch_dir = Path(result.result["dir"])
        self.attach(batch_dir)
        return result.result

    # -- layout ---------------------------------------------------------
    def render_layout_candidate(self, part: str, *, scale: int, margin_mm: int,
                                source: str | Path | None = None) -> dict[str, Any]:
        params: dict[str, Any] = {
            "batch_id": self._batch_id(),
            "part": str(part),
            "scale": int(scale),
            "margin_mm": int(margin_mm),
        }
        if source is not None:
            params["source"] = str(Path(source).expanduser().resolve())
        envelope = self.call("render_layout_candidate", params)
        self._remember_undo(part, envelope)
        return dict(envelope.result)

    def render_page_turn(self, part: str, page: int, measure: int) -> dict[str, Any]:
        envelope = self.call("render_candidate", {"batch_id": self._batch_id(), "part": part,
                                                  "page": page, "break_before": measure})
        self._remember_undo(part, envelope)
        return dict(envelope.result)

    def adopt(self, part: str, *, expected_pdf_sha256: str | None = None) -> dict[str, Any]:
        envelope = self.call(
            "adopt_candidate",
            {"batch_id": self._batch_id(), "part": str(part),
             **({"expected_pdf_sha256": expected_pdf_sha256} if expected_pdf_sha256 else {})},
            approve=True,
        )
        self._remember_undo(part, envelope)
        return dict(envelope.result)

    def revert(self, part: str) -> dict[str, Any]:
        """Undo the pending render + adoption chain for one part.

        One click in the desktop restores the pre-trial original: the adoption
        undo is applied first, then the candidate-render undo.
        """

        if not self._part_dirty(part):
            raise BridgeError("该声部没有可由 agentd 撤回的写入")
        tokens = self._undo_tokens(part)
        if not tokens:
            raise BridgeError("该声部没有可由 agentd 撤回的写入")
        applied: list[dict[str, Any]] = []
        last: dict[str, Any] | None = None
        while tokens:
            token = tokens.pop()
            envelope = self.call("revert", {"undo_token": token})
            last = dict(envelope.result)
            applied.append({"tool": last.get("tool"), "token": token})
            if not self._part_dirty(part):
                break
        self._write_undo_tokens(part, tokens)
        result = dict(last or {})
        result["reverts"] = applied
        result["restored_to_original"] = not self._part_dirty(part)
        return result

    def find_candidate(self, part: str) -> dict[str, Any] | None:
        _entry, _dir, manifest = self.case.get_batch(self._batch_id())
        for score in manifest.get("scores", []):
            for output in score.get("outputs", []):
                if str(part) in {str(output.get("id")), str(output.get("name")),
                                 str(output.get("file"))}:
                    return output.get("layout_candidate")
        return None

    # -- review / delivery ---------------------------------------------
    def record_signoff(self, reviewer: str, note: str = "") -> dict[str, Any]:
        return dict(self.call("record_signoff", {
            "batch_id": self._batch_id(),
            "reviewer": str(reviewer),
            "decision": "approved",
            "note": str(note),
        }).result)

    def signoff(self) -> dict[str, Any] | None:
        path = Path(self._batch_dir()) / "signoff.json"
        if not path.is_file():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None

    def bundle(self, *, require_signoff: bool = True) -> dict[str, Any]:
        return dict(self.call(
            "bundle_delivery",
            {"batch_id": self._batch_id(), "require_signoff": bool(require_signoff)},
            approve=True,
        ).result)

    # -- internals ------------------------------------------------------
    def source_path(self) -> Path | None:
        """Best-effort source score registered for the attached batch."""

        if self.batch_dir is None:
            return None
        directory = self.batch_dir.resolve()
        for entry in self.case.load().get("batches", {}).values():
            if not entry.get("external") or Path(entry.get("dir", "")) != directory:
                continue
            if entry.get("source"):
                candidate = Path(entry["source"])
                return candidate if candidate.is_file() else None
            if entry.get("score_id"):
                try:
                    return self.case.get_import(str(entry["score_id"]))[1]
                except WorkspaceError:
                    return None
        return None

    def _batch_dir(self) -> Path:
        if self.batch_dir is None:
            raise BridgeError("桥接尚未绑定批次")
        return self.batch_dir

    def _batch_id(self) -> str:
        if self.batch_dir is None:
            raise BridgeError("桥接尚未绑定批次")
        directory = self.batch_dir.resolve()
        data = self.case.load()
        for ident, entry in data.get("batches", {}).items():
            if entry.get("external") and Path(entry.get("dir", "")) == directory:
                return str(ident)
        record = self.case.attach_batch(directory)
        return str(record["batch_id"])

    # -- undo index (operator convenience; receipts stay authoritative) --
    def _undo_path(self) -> Path:
        return self.session.root / UNDO_INDEX

    def _read_undo(self) -> dict[str, Any]:
        path = self._undo_path()
        if not path.is_file():
            return {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        return {str(key): value for key, value in data.items() if value}

    def _write_undo(self, data: dict[str, Any]) -> None:
        self._undo_path().write_text(
            json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )

    def _remember_undo(self, part: str, envelope: Envelope) -> None:
        undo = getattr(envelope, "undo", None)
        token = getattr(undo, "token", None) if undo is not None else None
        if not token:
            return
        tokens = self._undo_tokens(part)
        if str(token) not in tokens:
            tokens.append(str(token))
        self._write_undo_tokens(part, tokens)

    def _write_undo_tokens(self, part: str, tokens: list[str]) -> None:
        data = self._read_undo()
        if tokens:
            data[str(part)] = list(tokens)  # type: ignore[assignment]
        else:
            data.pop(str(part), None)
        self._write_undo(data)

    def _undo_tokens(self, part: str) -> list[str]:
        data = self._read_undo()
        value = data.get(str(part))
        tokens = [str(item) for item in value] if isinstance(value, list) else []
        # Conductor calls appear in the journal even when the desktop already
        # has indexed earlier writes. Merge both sources in execution order.
        # Fallback: this part's successful receipts, oldest first.
        found: list[str] = []
        for record in self.session.read_journal():
            if not record.get("ok"):
                continue
            tool = str(record.get("tool") or "")
            if tool not in _UNDOABLE_TOOLS:
                continue
            result = record.get("result") or {}
            target = str(result.get("part") or result.get("part_name") or "")
            if target != str(part):
                continue
            token = (record.get("undo") or {}).get("token")
            if token:
                found.append(str(token))
        ordered = dict.fromkeys([*found, *tokens])
        return [token for token in ordered if (self.session.rollback_dir / f"{token}.json").is_file()]

    def _part_dirty(self, part: str) -> bool:
        _entry, _dir, manifest = self.case.get_batch(self._batch_id())
        for score in manifest.get("scores", []):
            for output in score.get("outputs", []):
                if str(part) in {str(output.get("id")), str(output.get("name")),
                                 str(output.get("file"))}:
                    return bool(output.get("layout_candidate")
                                or output.get("previous_layout"))
        return False


__all__ = ["AgentdBridge", "BridgeError"]
