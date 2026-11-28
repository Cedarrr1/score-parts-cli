"""Independent on-disk candidate checks. No model or generation is invoked."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from xml.etree import ElementTree as ET

from .engine import _part_name, _read_musicxml, _title
from .quality import check_pdf, finding

VERSION = "1.1"
LAYOUT_ATTRIBUTES = {"default-x", "default-y", "relative-x", "relative-y"}


def canonical(element):
    """Conservative ordered representation: discard only documented layout fields."""
    attrs = tuple(sorted((k, v) for k, v in element.attrib.items()
                         if k not in LAYOUT_ATTRIBUTES and not (element.tag == "measure" and k == "width")))
    text = element.text or ""
    if not text.strip():
        text = ""
    return (element.tag, attrs, text,
            tuple(canonical(c) for c in element if c.tag != "print"))


def digest(element):
    return hashlib.sha256(json.dumps(canonical(element), ensure_ascii=False).encode()).hexdigest()


def _identity(root):
    actual = [p.get("id") for p in root.findall("part")]
    declared = [p.get("id") for p in root.findall("./part-list/score-part")]
    return (bool(actual) and all(actual) and all(declared)
            and len(set(actual)) == len(actual) and len(set(declared)) == len(declared)
            and set(actual) == set(declared))


def _first_difference(a, b, path="measure"):
    if canonical(a) == canonical(b):
        return None
    if a.tag != b.tag or canonical(a)[:3] != canonical(b)[:3]:
        return path
    ac, bc = [c for c in a if c.tag != "print"], [c for c in b if c.tag != "print"]
    for i, (x, y) in enumerate(zip(ac, bc), 1):
        difference = _first_difference(x, y, f"{path}/{x.tag}[{i}]")
        if difference:
            return difference
    return path + "/children"


def verify_part(score: Path, part: Path, part_id: str, pdf: Path | None = None,
                *, max_pages: int | None = None) -> dict:
    coverage = {name: "not_checked" for name in (
        "identity", "part_metadata", "measure_content", "transpose_preservation", "pdf_geometry",
        "pitch_mode_interpretation", "symbol_collisions", "musical_page_turns")}
    result = {"schema_version": 1, "verifier_version": VERSION, "hard_pass": False,
              "review_required": True, "coverage": coverage, "findings": [], "metrics": {},
              "execution_error": False}
    issues = result["findings"]
    try:
        source, candidate = _read_musicxml(Path(score)), _read_musicxml(Path(part))
        coverage["identity"] = "checked"
        if not _identity(source) or not _identity(candidate):
            issues.append(finding("E_PART_IDENTITY", "error", "Part declarations must match unique actual IDs"))
        source_parts = [p for p in source.findall("part") if p.get("id") == part_id]
        parts = candidate.findall("part")
        if len(source_parts) != 1 or len(parts) != 1 or parts[0].get("id") != part_id:
            issues.append(finding("E_PART_SET", "error", "Candidate must contain exactly the selected part"))
        else:
            # Avoid XPath interpretation of arbitrary IDs.
            source_meta = next((x for x in source.findall("./part-list/score-part") if x.get("id") == part_id), None)
            part_meta = next((x for x in candidate.findall("./part-list/score-part") if x.get("id") == part_id), None)
            coverage["part_metadata"] = "checked"
            if source_meta is None or part_meta is None or canonical(source_meta) != canonical(part_meta):
                issues.append(finding("E_PART_METADATA", "error", "Instrument metadata changed"))
            before, after = source_parts[0].findall("measure"), parts[0].findall("measure")
            coverage["measure_content"] = coverage["transpose_preservation"] = "checked"
            result["metrics"].update(source_measures=len(before), candidate_measures=len(after), measures=[])
            if not before or len(before) != len(after):
                issues.append(finding("E_MEASURE_COUNT", "error", "Measure count mismatch or empty source",
                                      evidence=f"source={len(before)} candidate={len(after)}"))
            for index, (a, b) in enumerate(zip(before, after), 1):
                hashes = {"index": index, "number": a.get("number"), "source": digest(a), "candidate": digest(b)}
                result["metrics"]["measures"].append(hashes)
                if hashes["source"] != hashes["candidate"]:
                    item = finding("E_MEASURE_CONTENT", "error", "Measure content changed",
                                   evidence=_first_difference(a, b) or "measure")
                    item.update(measure_index=index, measure_number=a.get("number"))
                    issues.append(item)
            if pdf is not None:
                name = _part_name(source_meta, part_id) if source_meta is not None else part_id
                qc = check_pdf(Path(pdf), _title(source, Path(score).stem), name or part_id, len(before))
                coverage["pdf_geometry"] = "checked"
                issues.extend(qc["findings"])
                result["metrics"].update(pages=qc["pages"], max_pages=max_pages,
                                         page_excess=max(0, qc["pages"] - max_pages) if max_pages is not None else 0)
                if max_pages is not None and qc["pages"] > max_pages:
                    issues.append(finding("E_PAGE_LIMIT", "warning", "Page target exceeded",
                                          evidence=f"actual={qc['pages']} max={max_pages}"))
        result["hard_pass"] = not any(i["severity"] == "error" for i in issues)
    except Exception as error:
        result["execution_error"] = True
        issues.append(finding("E_VERIFY_INPUT", "error", "Verification could not complete", evidence=str(error)))
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(prog="score-parts-verify")
    parser.add_argument("--score", type=Path, required=True)
    parser.add_argument("--part", type=Path, required=True)
    parser.add_argument("--part-id", required=True)
    parser.add_argument("--pdf", type=Path, required=True)
    parser.add_argument("--max-pages", type=int)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if args.max_pages is not None and args.max_pages < 1:
        parser.error("--max-pages must be positive")
    result = verify_part(args.score, args.part, args.part_id, args.pdf, max_pages=args.max_pages)
    print(json.dumps(result, ensure_ascii=True, indent=2))
    return 2 if result["execution_error"] else (0 if result["hard_pass"] else 1)


if __name__ == "__main__":
    raise SystemExit(main())
