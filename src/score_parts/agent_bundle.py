"""Explicit human-reviewed packaging of an agent candidate, with fresh checks."""
import argparse
import copy
import json
import zipfile
from pathlib import Path

from .agent_tools import sha, write_json
from .verifier import verify_part


def resolve_source(plan, *, source_override=None, path_map=None):
    if source_override is not None and path_map is not None:
        raise ValueError("Choose either source override or path map")
    original = Path(plan["source"])
    source = original
    relocation = {"original_source": str(original), "method": "original"}
    if source_override is not None:
        source = Path(source_override).resolve()
        relocation["method"] = "source_override"
    elif path_map is not None:
        mapping = json.loads(Path(path_map).read_text(encoding="utf-8"))
        try:
            relative = original.relative_to(Path(mapping["old_root"]))
        except ValueError as error:
            raise ValueError("Source is outside the mapped old root") from error
        if ".." in relative.parts:
            raise ValueError("Unsafe source mapping")
        new_root = Path(mapping["new_root"]).resolve()
        source = (new_root / relative).resolve()
        if not source.is_relative_to(new_root):
            raise ValueError("Source escaped mapped root")
        relocation.update(method="path_map", path_map_sha256=sha(Path(path_map)))
    if sha(source) != plan["source_sha256"]:
        raise ValueError("Original source changed after generation (source hash mismatch)")
    relocation.update(resolved_source=str(source.resolve()), source_sha256=plan["source_sha256"])
    return source, relocation


def bundle(directory, *, confirm_review=False, source_override=None, path_map=None):
    if not confirm_review:
        raise ValueError("Human review confirmation is required")
    directory = Path(directory).resolve()
    receipt = json.loads((directory / "receipt.json").read_text(encoding="utf-8"))
    plan = json.loads((directory / "plan.json").read_text(encoding="utf-8"))
    if not receipt["hard_pass"] or not receipt.get("selected_candidate"):
        raise ValueError("No hard-verified candidate to deliver")
    files = {}
    for kind in ("xml", "pdf"):
        record = receipt["artifacts"][kind]
        relative = Path(record["path"])
        path = (directory / relative).resolve()
        if relative.is_absolute() or not path.is_relative_to(directory):
            raise ValueError("Unsafe artifact path")
        if sha(path) != record["sha256"]:
            raise ValueError("Candidate artifact changed after verification")
        files[kind] = path
    source, relocation = resolve_source(plan, source_override=source_override, path_map=path_map)
    report = verify_part(source, files["xml"], plan["part_id"], files["pdf"], max_pages=plan["max_pages"])
    if not report["hard_pass"]:
        raise ValueError("Fresh verification failed")
    receipt = copy.deepcopy(receipt)
    receipt.update(reviewed=True, packaged=True, status="packaged", verification=report,
                   source_resolution=relocation, original_receipt_sha256=sha(directory / "receipt.json"),
                   original_plan_sha256=sha(directory / "plan.json"))
    destination = directory / "delivery.zip"
    number = 2
    while destination.exists() or destination.with_suffix(".receipt.json").exists():
        destination = directory / f"delivery-v{number}.zip"
        number += 1
    temporary = directory / ".delivery-staging.zip"
    if temporary.exists():
        raise ValueError("Staging package already exists")
    try:
        with zipfile.ZipFile(temporary, "x", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("receipt.json", json.dumps(receipt, ensure_ascii=False, indent=2))
            for path in files.values():
                archive.write(path, path.relative_to(directory).as_posix())
            archive.write(directory / "report.md", "report.md")
        temporary.replace(destination)
        write_json(destination.with_suffix(".receipt.json"), receipt)
    finally:
        temporary.unlink(missing_ok=True)
    return destination


def main(argv=None):
    parser = argparse.ArgumentParser(prog="score-parts-agent-bundle")
    parser.add_argument("run", type=Path)
    parser.add_argument("--confirm-review", action="store_true")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--source-override", type=Path, help="Relocated source; original SHA-256 must match")
    source.add_argument("--path-map", type=Path, help="Explicit old_root/new_root migration map")
    args = parser.parse_args(argv)
    try:
        print(bundle(args.run, confirm_review=args.confirm_review,
                     source_override=args.source_override, path_map=args.path_map))
        return 0
    except Exception as error:
        parser.exit(2, f"Error: {error}\n")


if __name__ == "__main__":
    raise SystemExit(main())
