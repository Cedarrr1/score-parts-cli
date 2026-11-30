"""Case workspace: the files a delivery session owns are the source of truth.

Layout under ``<session>/case`` (all state-tracked)::

    case.json                 imports and batches registry (handles only)
    sources/<score_id>.xml     normalized copy of an imported score
    parts/batch-*/             per-score batch produced by the kernel

Tools exchange handles (``score_id``, ``batch_id``), never raw paths for agent
callers.  The store itself is intentionally dumb: copy, hash, register, and
fail loudly when a handle is missing.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from score_parts import batch as batch_module
from score_parts import engine

from ..contracts.envelope import ContractError, digest_file

CASE_DIR = "case"
CASE_FILE = "case.json"
SOURCES_DIR = "sources"
PARTS_DIR = "parts"
CASE_FORMAT = 1


class WorkspaceError(ContractError):
    """A handle cannot be resolved or the case registry is corrupt."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _safe_token(value: str) -> str:
    cleaned = "".join(ch for ch in str(value) if ch.isalnum() or ch in "-_")
    return cleaned or "case"


class CaseStore:
    """Filesystem-backed import/batch registry for one session."""

    def __init__(self, session) -> None:
        self.session = session
        self.root = session.root / CASE_DIR
        self.case_file = self.root / CASE_FILE
        self.sources_dir = self.root / SOURCES_DIR
        self.parts_dir = self.root / PARTS_DIR
        self.sources_dir.mkdir(parents=True, exist_ok=True)
        self.parts_dir.mkdir(parents=True, exist_ok=True)

    # -- registry -------------------------------------------------------
    def load(self) -> dict[str, Any]:
        if not self.case_file.exists():
            return {"format": CASE_FORMAT, "updated_at": _now(), "imports": {}, "batches": {}}
        try:
            data = json.loads(self.case_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise WorkspaceError(f"case.json 无法读取: {error}") from error
        if data.get("format") != CASE_FORMAT:
            raise WorkspaceError(f"不支持的 case 格式: {data.get('format')}")
        data.setdefault("imports", {})
        data.setdefault("batches", {})
        return data

    def save(self, data: dict[str, Any]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        data = dict(data)
        data["format"] = CASE_FORMAT
        data["updated_at"] = _now()
        temporary = self.case_file.with_name(self.case_file.name + ".tmp")
        temporary.write_text(
            json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        os.replace(temporary, self.case_file)

    # -- imports --------------------------------------------------------
    def import_score(self, source: str | Path, *, score_id: str | None = None) -> dict[str, Any]:
        source_path = Path(source).expanduser().resolve()
        if not source_path.is_file():
            raise WorkspaceError(f"总谱文件不存在: {source_path}")
        raw = source_path.read_bytes()
        sha = hashlib.sha256(raw).hexdigest()
        sid = _safe_token(score_id) if score_id else f"score-{sha[:12]}"
        suffix = source_path.suffix.lower() or ".musicxml"
        if suffix not in {".musicxml", ".xml", ".mxl"}:
            raise WorkspaceError(f"不支持的乐谱格式: {suffix}")
        destination = self.sources_dir / f"{sid}{suffix}"
        if destination.exists():
            existing = hashlib.sha256(destination.read_bytes()).hexdigest()
            if existing != sha:
                raise WorkspaceError(f"score_id 已被另一份总谱占用: {sid}")
        info = engine.inspect_score(source_path)
        destination.write_bytes(raw)
        data = self.load()
        entry = {
            "score_id": sid,
            "file": destination.relative_to(self.session.root).as_posix(),
            "original_name": source_path.name,
            "sha256": sha,
            "bytes": len(raw),
            "title": info.get("title", source_path.stem),
            "parts": info.get("parts", []),
            "imported_at": _now(),
        }
        data["imports"][sid] = entry
        self.save(data)
        return entry

    def get_import(self, score_id: str) -> tuple[dict[str, Any], Path]:
        data = self.load()
        entry = data["imports"].get(str(score_id))
        if entry is None:
            raise WorkspaceError(f"未知的总谱句柄: {score_id}")
        path = self.session.root / entry["file"]
        if not path.is_file():
            raise WorkspaceError(f"会话内总谱文件丢失: {entry['file']}")
        return entry, path

    # -- batches --------------------------------------------------------
    def attach_batch(self, batch_dir: str | Path, *, batch_id: str | None = None,
                     source: str | Path | None = None) -> dict[str, Any]:
        """Register an existing batch directory (produced outside the store)."""

        directory = Path(batch_dir).expanduser().resolve()
        manifest_path = directory / "manifest.json"
        if not manifest_path.is_file():
            raise WorkspaceError(f"批次清单不存在: {manifest_path}")
        manifest = batch_module.read_manifest(directory)
        ident = _safe_token(batch_id) if batch_id else _safe_token(directory.name)
        data = self.load()
        existing = data["batches"].get(ident)
        if existing is not None and Path(str(existing.get("dir") or "")) != directory:
            raise WorkspaceError(f"batch_id 已被另一批次占用: {ident}")
        refreshed_source = (
            str(Path(source).expanduser().resolve()) if source
            else (existing or {}).get("source")
        )
        record = {
            "batch_id": ident,
            "score_id": None,
            "dir": directory.as_posix(),
            "external": True,
            "source": refreshed_source,
            "manifest_sha256": digest_file(manifest_path),
            "created_at": (existing or {}).get("created_at") or _now(),
            "parts": [
                {
                    "id": output.get("id"),
                    "name": output.get("name"),
                    "file": output.get("file"),
                    "pages": output.get("pages"),
                }
                for score in manifest.get("scores", [])
                for output in score.get("outputs", [])
            ],
        }
        data["batches"][ident] = record
        self.save(data)
        return record

    def create_parts(self, score_id: str, *, scale: int = 70,
                     selected: list[str] | None = None,
                     output_root: str | Path | None = None) -> dict[str, Any]:
        entry, source = self.get_import(score_id)
        chosen = None
        if selected:
            chosen = {str(source.resolve()): [str(part) for part in selected]}
        root = Path(output_root).expanduser().resolve() if output_root else self.parts_dir
        batch_dir = batch_module.run_batch(
            [source], root, scale=int(scale), selected=chosen
        )
        manifest = batch_module.read_manifest(batch_dir)
        manifest_path = batch_dir / "manifest.json"
        data = self.load()
        batch_id = batch_dir.name
        external = root != self.parts_dir
        record = {
            "batch_id": batch_id,
            "score_id": str(score_id),
            "dir": batch_dir.as_posix() if external else batch_dir.relative_to(self.session.root).as_posix(),
            "external": external,
            "source": str(source.resolve()),
            "manifest_sha256": digest_file(manifest_path),
            "created_at": _now(),
            "parts": [
                {
                    "id": output.get("id"),
                    "name": output.get("name"),
                    "file": output.get("file"),
                    "pages": output.get("pages"),
                }
                for score in manifest.get("scores", [])
                for output in score.get("outputs", [])
            ],
        }
        data["batches"][batch_id] = record
        self.save(data)
        return record

    def get_batch(self, batch_id: str) -> tuple[dict[str, Any], Path, dict[str, Any]]:
        data = self.load()
        entry = data["batches"].get(str(batch_id))
        if entry is None:
            raise WorkspaceError(f"未知的批次句柄: {batch_id}")
        if entry.get("external"):
            batch_dir = Path(entry["dir"])
        else:
            batch_dir = self.session.root / entry["dir"]
        if not (batch_dir / "manifest.json").is_file():
            raise WorkspaceError(f"批次清单丢失: {entry['dir']}")
        return entry, batch_dir, batch_module.read_manifest(batch_dir)

    # -- rollback helpers ----------------------------------------------
    def transaction(self, tool: str, *, modify=(), create=()):
        from .rollback import WriteTransaction

        return WriteTransaction(self.session, tool, modify=list(modify), create=list(create))

    def apply_undo(self, token: str):
        from .rollback import apply_undo

        return apply_undo(self.session, token)


def copy_into(root: Path, source: Path) -> Path:
    """Copy ``source`` under ``root`` keeping its name; return destination."""

    destination = root / Path(source).name
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, destination)
    return destination
