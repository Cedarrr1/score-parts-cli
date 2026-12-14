"""Bounded continuation of each frozen first-decision cell."""
from concurrent.futures import ThreadPoolExecutor
import shutil
from run_p2_knowledge import (OUT, DATA, Path, read, tasks, codes, verified, sha,
                              APIController, compact, Workbench, write_json)

DEST = OUT.parent / "p2-knowledge-continuation"


def run(cell, inputs, task_map):
    task, rep, arm = cell
    name = f"{task}-{rep}-{arm}"
    original, dest = OUT/name, DEST/name
    dest.mkdir()
    first = read(original/"result.json")
    t, frame = task_map[task], inputs["frames"][task]
    history = [{"system": inputs["system"] + ("\n"+inputs["skill"] if arm == "skill" else "")},
               {"task": frame}]
    events = []
    adapter = APIController()
    assert adapter.model == "deepseek-flash" and adapter.reasoning_effort == "none"
    assert adapter.configuration["base_url"].rstrip("/") == "https://api.deepseek.com"
    action = first["action"]
    stop = "decision_limit"
    targets = []
    mods = 0
    if action["tool"] != "finish":
        shutil.copytree(original/"candidates", dest/"candidates")
        wb = Workbench(DATA/t["source"], t["part_id"], dest/"candidates", max_pages=t["max_pages"])
        p = wb.directory/"c000"
        rec = read(p/"candidate.json")
        rec.update(xml=str(p/"part.musicxml"), pdf=str(p/"part.pdf"), verification=frame["verification"])
        wb.candidates["c000"] = rec
        wb.attempts.add((rec["hashes"]["xml"], rec["layout"]["scale"], rec["layout"]["margin_mm"]))
        assert not first["created"]
    for step in range(1, 6):
        if step == 1:
            usage, meta = first["usage"], first["response_meta"]
        else:
            write_json(dest/f"input-{step}.json", history)
            try:
                action = adapter.next_action(history, inputs["tools"], 512)
            except Exception as err:
                stop = "provider_error_"+type(err).__name__
                break
            usage, meta = adapter.last_usage, adapter.last_response_meta
        event = {"step": step, "action": action, "usage": usage, "meta": meta}
        events.append(event)
        tool, args = action["tool"], action["arguments"]
        if tool in ("finish", "escalate"):
            stop = tool
            break
        patch = tool == "apply_layout_patch" and not args.get("dry_run")
        if patch and mods == 2:
            stop = "modification_limit"
            break
        result = wb.call(tool, args)
        if step == 1:
            assert result["ok"] == first["tool_ok"] and result["error_code"] == first["error_code"]
        event["observation"] = compact(result)
        if patch and result["ok"]:
            child, = result["artifacts"]
            report = verified(t, Path(child["xml"]).parent, child["hashes"])
            mods += 1
            if report["hard_pass"] and not codes(report):
                targets.append(step)
            event.update(child=child["id"], validated=report)
        history.append({"action": action, "observation": event["observation"]})
    row = {"task": task, "repeat": rep, "arm": arm, "difficulty": t["difficulty"],
           "events": events, "modifications": mods, "target_steps": targets, "stop": stop}
    write_json(dest/"result.json", row)
    return row


if __name__ == "__main__":
    reg = read(OUT/"registration.json")
    assert sha(OUT/"inputs.json") == reg["inputs_sha256"]
    inputs, task_map = read(OUT/"inputs.json"), tasks()
    DEST.mkdir(exist_ok=False)
    write_json(DEST/"registration.json", {"first_stage": sha(OUT/"registration.json"),
               "limits": {"decisions_including_first": 5, "new_candidates": 2, "output_per_decision": 512},
               "primary": "Any independently verified new candidate meets page, content, part and geometry targets",
               "stops": ["finish","escalate","decision_limit","attempted_third_modification","provider_error"],
               "first_observation": "Replay original tool and arguments on copy of original candidate; no new first model call",
               "cells": reg["cells"], "runner_sha256": sha(Path(__file__))})
    with ThreadPoolExecutor(max_workers=3) as pool:
        rows = list(pool.map(lambda c: run(c, inputs, task_map), reg["cells"]))
    write_json(DEST/"results.json", rows)
