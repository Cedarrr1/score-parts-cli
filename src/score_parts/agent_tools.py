"""Typed, restricted filesystem tools shared by all controllers."""
from __future__ import annotations

import hashlib
import importlib.metadata
import json
from datetime import datetime, timezone
from pathlib import Path

from .engine import _read_musicxml, _single_part, _engrave, _verovio_resources, inspect_score
from .verifier import verify_part, _identity

SCALES = (70, 65, 60)
MARGINS = (12, 15, 18)
TOOL_NAMES = ("inspect_score", "extract_part", "render_part", "verify_part", "inspect_layout", "apply_layout_patch")


def write_json(path, value):
    temporary = Path(path).with_suffix(".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class Workbench:
    def __init__(self, source, part_id, directory, *, max_pages=None):
        self.source, self.part_id, self.directory = Path(source).resolve(), part_id, Path(directory).resolve()
        self.directory.mkdir(parents=True, exist_ok=True)
        self.max_pages = max_pages
        self.info = inspect_score(self.source)
        root = _read_musicxml(self.source)
        if not _identity(root):
            raise ValueError("E_PART_IDENTITY: score IDs must be unique and declared")
        part = next((p for p in self.info["parts"] if p["id"] == part_id), None)
        if part is None:
            raise ValueError("E_PART_SET: unknown part ID")
        self.name = part["name"]
        self.source_hash = sha(self.source)
        self.candidates = {}
        self.attempts = set()

    def provenance(self):
        return {"source_sha256": self.source_hash, "verovio": importlib.metadata.version("verovio"),
                "tool_version": "1.0", "time": datetime.now(timezone.utc).isoformat()}

    def _candidate(self, candidate_id):
        if candidate_id not in self.candidates:
            raise ValueError("Unknown candidate ID")
        record = self.candidates[candidate_id]
        for name, expected in record.get("hashes", {}).items():
            if sha(record[name]) != expected:
                raise ValueError("E_CANDIDATE_CHANGED: candidate artifact changed outside its tool")
        return record

    def _create(self, parent=None):
        candidate_id = f"c{len(self.candidates):03d}"
        folder = self.directory / candidate_id
        folder.mkdir()
        xml = folder / "part.musicxml"
        if parent:
            xml.write_bytes(Path(parent["xml"]).read_bytes())
        else:
            xml.write_bytes(_single_part(_read_musicxml(self.source), self.part_id))
        record = {"id": candidate_id, "parent": parent["id"] if parent else None,
                  "xml": str(xml), "pdf": str(folder / "part.pdf"), "layout": None,
                  "verification": None, "provenance": self.provenance(), "hashes": {"xml": sha(xml)}}
        self.candidates[candidate_id] = record
        return record

    def _persist(self, record):
        write_json(Path(record["xml"]).parent / "candidate.json", record)

    def _render(self, record, scale, margin_mm):
        key = (sha(record["xml"]), scale, margin_mm)
        if key in self.attempts:
            raise ValueError("E_REPEAT_ACTION: choose untried scale/margin parameters or escalate; this content and layout were already attempted")
        self.attempts.add(key)
        with _verovio_resources() as resources:
            writer = _engrave(Path(record["xml"]).read_bytes(), self.info["title"], self.name,
                              resources, scale, margin_mm)
        target = Path(record["pdf"])
        temporary = target.with_suffix(".tmp")
        with temporary.open("wb") as stream:
            writer.write(stream)
        temporary.replace(target)
        record["hashes"]["pdf"] = sha(target)
        record["layout"] = {"scale": scale, "margin_mm": margin_mm}
        record["verification"] = verify_part(self.source, Path(record["xml"]), self.part_id,
                                              target, max_pages=self.max_pages)
        self._persist(record)
        return record

    def call(self, name, arguments=None):
        args = dict(arguments or {})
        result = {"ok": False, "artifacts": [], "metrics": {}, "findings": [],
                  "error_code": None, "hint": "", "provenance": self.provenance()}
        try:
            if sha(self.source) != self.source_hash:
                raise ValueError("E_SOURCE_CHANGED: source changed during run")
            if name not in TOOL_NAMES:
                raise ValueError("Unknown tool")
            allowed = {
                "inspect_score": set(), "extract_part": {"dry_run"},
                "render_part": {"candidate_id", "scale", "margin_mm", "dry_run"},
                "verify_part": {"candidate_id"}, "inspect_layout": {"candidate_id"},
                "apply_layout_patch": {"candidate_id", "scale", "margin_mm", "dry_run"}}[name]
            if set(args) - allowed:
                raise ValueError("Unexpected tool arguments")
            if "dry_run" in args and not isinstance(args["dry_run"], bool):
                raise ValueError("dry_run must be boolean")
            if name == "inspect_score":
                result["metrics"] = self.info
            elif name == "extract_part":
                if args.get("dry_run"):
                    result["metrics"] = {"diff": "Create a single-part MusicXML candidate", "part_id": self.part_id}
                else:
                    if self.candidates:
                        raise ValueError("Part already extracted; use existing candidate")
                    record = self._create()
                    self._persist(record)
                    result["artifacts"] = [record]
            else:
                record = self._candidate(args.get("candidate_id"))
                if name in {"render_part", "apply_layout_patch"}:
                    scale, margin = args.get("scale", 70), args.get("margin_mm", 12)
                    if type(scale) is not int or type(margin) is not int or scale not in SCALES or margin not in MARGINS:
                        raise ValueError("Allowed scale=70/65/60 and margin_mm=12/15/18")
                    if name == "render_part" and record["layout"] is not None:
                        raise ValueError("Rendered candidate is immutable; use apply_layout_patch")
                    if args.get("dry_run"):
                        result["metrics"] = {"diff": {"before": record["layout"], "after": {"scale": scale, "margin_mm": margin}}}
                    else:
                        if name == "apply_layout_patch":
                            if record["verification"] is None or not record["verification"]["hard_pass"]:
                                raise ValueError("Layout repair requires a structurally valid, rendered parent")
                            if (sha(record["xml"]), scale, margin) in self.attempts:
                                raise ValueError("E_REPEAT_ACTION: choose untried scale/margin parameters or escalate; changing parent does not create a new layout")
                            if len(self.candidates) >= 4:
                                raise ValueError("E_REPAIR_LIMIT: three modification candidates exhausted")
                            record = self._create(record)
                        self._render(record, scale, margin)
                        result["artifacts"] = [record]
                else:
                    if record["layout"] is None:
                        raise ValueError("Render candidate before PDF inspection")
                    record["verification"] = verify_part(self.source, Path(record["xml"]), self.part_id,
                                                          Path(record["pdf"]), max_pages=self.max_pages)
                    self._persist(record)
                    result["artifacts"] = [record]
                if record["verification"]:
                    result["metrics"] = record["verification"]["metrics"]
                    result["findings"] = record["verification"]["findings"]
            result["ok"] = True
        except Exception as error:
            message = str(error)
            result["error_code"] = message.split(":", 1)[0] if message.startswith("E_") else "E_TOOL_INPUT"
            result["hint"] = message
        return result


def tool_schemas():
    schemas = []
    for name in TOOL_NAMES:
        properties = {}
        required = []
        if name not in {"inspect_score", "extract_part"}:
            properties["candidate_id"] = {"type": "string"}
            required.append("candidate_id")
        if name in {"render_part", "apply_layout_patch"}:
            properties.update(scale={"type": "integer", "enum": list(SCALES)},
                              margin_mm={"type": "integer", "enum": list(MARGINS)})
        if name in {"extract_part", "render_part", "apply_layout_patch"}:
            properties["dry_run"] = {"type": "boolean"}
        schemas.append({"type": "function", "name": name,
                        "description": f"Restricted score tool: {name}. Results include evidence and candidate IDs.",
                        "parameters": {"type": "object", "properties": properties, "required": required,
                                       "additionalProperties": False}})
    return schemas
