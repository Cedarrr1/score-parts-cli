"""Shared helpers for domain tools (batch manifest lookup, no I/O side effects)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from score_parts import batch as batch_module
from score_parts import engine


class BatchLookupError(ValueError):
    """The requested part cannot be resolved unambiguously in a batch."""


def load_batch_part(batch_path: str | Path, part_ref: str) -> tuple[Path, dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Resolve ``part_ref`` against ``batch/manifest.json``.

    ``part_ref`` may be a part id (``P1``), a part name (``Violin 1``), the
    manifest file path, or the PDF file stem.  Ambiguity is an error, never a
    guess.
    """

    batch_dir = Path(batch_path).expanduser().resolve()
    if not batch_dir.is_dir():
        raise BatchLookupError(f"批次目录不存在: {batch_dir}")
    manifest = batch_module.read_manifest(batch_dir)
    wanted = str(part_ref).strip()
    matches: list[tuple[dict, dict]] = []
    for score in manifest.get("scores", []):
        for output in score.get("outputs", []):
            keys = {
                str(output.get("id", "")),
                str(output.get("name", "")),
                str(output.get("file", "")),
                Path(str(output.get("file", ""))).stem,
            }
            if wanted in keys:
                matches.append((score, output))
    if not matches:
        raise BatchLookupError(f"批次中找不到声部: {part_ref}")
    if len(matches) > 1:
        labels = [f"{score.get('title')} / {output.get('name')} ({output.get('id')})"
                  for score, output in matches]
        raise BatchLookupError(
            f"声部引用不唯一: {part_ref}（匹配 {len(matches)} 个：{'; '.join(labels)}）；请用 part id 或完整文件名"
        )
    score, output = matches[0]
    file_path = batch_dir / str(output["file"])
    if not file_path.is_file():
        raise BatchLookupError(f"批次清单中的 PDF 不存在: {file_path}")
    return batch_dir, manifest, score, output


def read_measures(source: Path, part_id: str) -> list:
    """Return the raw ``<measure>`` elements for one part."""

    root = engine._read_musicxml(Path(source))  # noqa: SLF001 - same package domain helper
    part = root.find(f"./part[@id='{part_id}']")
    if part is None:
        raise BatchLookupError(f"源谱中找不到声部: {part_id}")
    return part.findall("measure")
