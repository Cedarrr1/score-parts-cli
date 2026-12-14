"""Paired, one-decision knowledge experiment on the P2b development split."""
import argparse
import json
import random
import shutil
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from score_parts import skill_library
from score_parts.agent import compact, control_schemas
from score_parts.agent_tools import Workbench, sha, tool_schemas, write_json
from score_parts.evaluation import artifact_evidence
from score_parts.model_adapter import APIController
from score_parts.verifier import verify_part


DATA = Path("benchmarks/p2-hard-v2")
OUT = Path("output/p2-knowledge-first")
SYSTEM = ("The requested part is already extracted and rendered. Its current verification is supplied. "
          "Choose your next tool call for meeting the page limit and resolving geometric findings "
          "while preserving musical content. A page_turn_review finding requires human review only.")
TOOLS = [s for s in tool_schemas() if s["name"] in {"inspect_layout", "verify_part", "apply_layout_patch"}]
TOOLS += control_schemas("none")


def read(path):
    return json.loads(path.read_bytes())


def tasks():
    return {t["id"]: t for t in read(DATA / "tasks.json")
            if t["split"] == "development" and t["difficulty"] != "bounded_infeasible"}


def initial_dir(t):
    layout = t["initial_layout"]
    return (Path("output/p2b/calibration") / t["family"] /
            f"{layout['scale']}-{layout['margin_mm']}" / "candidates/c000")


def verified(t, directory, hashes):
    records = {k: {"path": f"part.{ext}", "sha256": hashes[k]} for k, ext in
               (("xml", "musicxml"), ("pdf", "pdf"))}
    evidence = artifact_evidence(t, DATA, {"artifacts": records}, directory)
    report = verify_part(DATA / t["source"], directory / "part.musicxml", t["part_id"],
                         directory / "part.pdf", max_pages=t["max_pages"])
    if report["metrics"]["pages"] != evidence["pages"]:
        raise ValueError("Independent page counts disagree")
    return compact(report)


def prepare():
    OUT.mkdir(parents=True, exist_ok=False)
    frames = {}
    cells = []
    for name, t in tasks().items():
        directory = initial_dir(t)
        record = read(directory / "candidate.json")
        assert record["layout"] == t["initial_layout"] and sha(DATA/t["source"]) == t["source_sha256"]
        report = verified(t, directory, record["hashes"])
        assert report["hard_pass"]
        frames[name] = {"part_id": t["part_id"], "max_pages": t["max_pages"], "candidate_id": "c000",
                        "layout": record["layout"], "verification": report}
        cells.extend((name, rep, arm) for rep in range(3) for arm in ("none", "skill"))
    assert len(cells) == 48
    random.Random(20261211).shuffle(cells)
    knowledge = skill_library.body("layout-repair") + "\n" + skill_library.reference("layout-repair")
    write_json(OUT/"inputs.json", {"frames": frames, "system": SYSTEM, "skill": knowledge, "tools": TOOLS})
    write_json(OUT/"registration.json", {"cells": cells, "model": "deepseek-flash", "effort": "none",
               "base_url": "https://api.deepseek.com", "max_output_tokens": 512, "requests_per_cell": 1,
               "primary": "new hard-valid candidate; fewer pages for page_reduction, removal of original actionable geometric findings without new findings or excess pages for geometric_recovery",
               "secondary": "real new candidate; meets all geometric and page targets; initially satisfied finish",
               "inputs_sha256": sha(OUT/"inputs.json"), "runner_sha256": sha(Path(__file__))})


def codes(report):
    return {f["code"] for f in report["findings"]} - {"page_turn_review"}


def execute(cell, inputs, reg, task_map):
    name, rep, arm = cell
    t = task_map[name]
    d = OUT / f"{name}-{rep}-{arm}"
    if (d/"result.json").exists():
        return
    d.mkdir(exist_ok=False)
    frame = inputs["frames"][name]
    system = inputs["system"] + ("\n" + inputs["skill"] if arm == "skill" else "")
    adapter = APIController()
    row = {"task": name, "repeat": rep, "arm": arm, "difficulty": t["difficulty"],
           "improved": False, "created": False, "target": False, "finish_control": False}
    try:
        action = adapter.next_action([{"system": system}, {"task": frame}], inputs["tools"], reg["max_output_tokens"])
    except Exception as error:
        row["provider_error"] = type(error).__name__
        write_json(d/"result.json", row)
        return
    row.update(action=action, usage=adapter.last_usage, response_meta=adapter.last_response_meta)
    write_json(d/"decision.json", row)
    tool, args = action["tool"], action["arguments"]
    if tool == "finish" and args == {}:
        row["finish_control"] = not codes(frame["verification"])
    if tool in {"inspect_layout", "verify_part", "apply_layout_patch"}:
        wb = Workbench(DATA/t["source"], t["part_id"], d/"candidates", max_pages=t["max_pages"])
        parent = wb.directory / "c000"
        shutil.copytree(initial_dir(t), parent)
        record = read(parent/"candidate.json")
        record.update(xml=str(parent/"part.musicxml"), pdf=str(parent/"part.pdf"),
                      verification=frame["verification"])
        wb.candidates["c000"] = record
        wb.attempts.add((record["hashes"]["xml"], record["layout"]["scale"], record["layout"]["margin_mm"]))
        result = wb.call(tool, args)
        row.update(tool_ok=result["ok"], error_code=result["error_code"])
        if result["ok"] and tool == "apply_layout_patch" and not args.get("dry_run"):
            child, = result["artifacts"]
            assert child["id"] != "c000" and child["parent"] == "c000"
            report = verified(t, Path(child["xml"]).parent, child["hashes"])
            row.update(created=True, verification=report)
            before = frame["verification"]
            row["target"] = report["hard_pass"] and not codes(report)
            if t["difficulty"] == "page_reduction":
                row["improved"] = report["hard_pass"] and report["metrics"]["pages"] < before["metrics"]["pages"]
            elif t["difficulty"] == "geometric_recovery":
                row["improved"] = row["target"]
    write_json(d/"result.json", row)


def run():
    reg = read(OUT/"registration.json")
    adapter = APIController()
    assert adapter.model == reg["model"] and adapter.reasoning_effort == reg["effort"]
    assert adapter.configuration["base_url"].rstrip("/") == reg["base_url"]
    assert sha(OUT/"inputs.json") == reg["inputs_sha256"] and sha(Path(__file__)) == reg["runner_sha256"]
    inputs, task_map = read(OUT/"inputs.json"), tasks()
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda cell: execute(cell, inputs, reg, task_map), reg["cells"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("phase", choices=("prepare", "run"))
    if parser.parse_args().phase == "prepare":
        prepare()
    else:
        run()
