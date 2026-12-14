"""Paired replication on the four P2b evaluation families, with isolated rendering."""
from concurrent.futures import ProcessPoolExecutor
import random
import shutil

from run_p2_knowledge import (
    APIController, DATA, OUT, Path, Workbench, codes, compact, initial_dir,
    read, sha, verified, write_json,
)

DEST = OUT.parent / "p2-knowledge-evaluation"


def tasks():
    return {t["id"]: t for t in read(DATA/"tasks.json")
            if t["split"] == "evaluation" and t["difficulty"] != "bounded_infeasible"}


def prepare():
    DEST.mkdir(exist_ok=False)
    inputs = read(OUT/"inputs.json")
    assert sha(OUT/"inputs.json") == read(OUT/"registration.json")["inputs_sha256"]
    frames = {}
    for name, task in tasks().items():
        folder = initial_dir(task)
        candidate = read(folder/"candidate.json")
        assert candidate["layout"] == task["initial_layout"] and sha(DATA/task["source"]) == task["source_sha256"]
        report = verified(task, folder, candidate["hashes"])
        assert report["hard_pass"] and (not codes(report)) == (task["difficulty"] == "already_satisfied")
        frames[name] = dict(part_id=task["part_id"], max_pages=task["max_pages"], candidate_id="c000",
                            layout=candidate["layout"], verification=report)
    inputs["frames"] = frames
    write_json(DEST/"inputs.json", inputs)
    cells = [(name, rep, arm) for name in frames for rep in range(3) for arm in ("none", "skill")]
    assert len(cells) == 48
    random.Random(20261212).shuffle(cells)
    write_json(DEST/"registration.json", dict(cells=cells, model="deepseek-flash", effort="none",
               decision_limit=5, modification_limit=2, output_limit=512,
               primary="Any independently verified target child on feasible repairs",
               focal_subgroup="Geometric recovery, paired by task and repeat; report per work",
               controls="Already satisfied: no real change and active finish",
               others="Page compression, target then finish, first-to-last gain, resource use descriptive only",
               scope="Previously examined P2b evaluation families, all P4; no new policy tuning",
               script_sha256=sha(Path(__file__)), inputs_sha256=sha(DEST/"inputs.json")))


def run(cell):
    name, rep, arm = cell
    inputs = read(DEST/"inputs.json")
    task = tasks()[name]
    frame = inputs["frames"][name]
    dest = DEST/f"{name}-{rep}-{arm}"
    if (dest/"result.json").exists():
        return read(dest/"result.json")
    dest.mkdir()
    adapter = APIController()
    assert (adapter.model, adapter.reasoning_effort) == ("deepseek-flash", "none")
    assert adapter.configuration["base_url"].rstrip("/") == "https://api.deepseek.com"
    wb = Workbench(DATA/task["source"], task["part_id"], dest/"candidates", max_pages=task["max_pages"])
    parent = wb.directory/"c000"
    shutil.copytree(initial_dir(task), parent)
    record = read(parent/"candidate.json")
    record.update(xml=str(parent/"part.musicxml"), pdf=str(parent/"part.pdf"), verification=frame["verification"])
    wb.candidates["c000"] = record
    wb.attempts.add((record["hashes"]["xml"], record["layout"]["scale"], record["layout"]["margin_mm"]))
    history = [{"system": inputs["system"] + ("\n"+inputs["skill"] if arm=="skill" else "")}, {"task": frame}]
    events, targets = [], []
    mods = 0
    stop = "decision_limit"
    for step in range(1, 6):
        write_json(dest/f"input-{step}.json", history)
        try:
            action = adapter.next_action(history, inputs["tools"], 512)
        except Exception as exc:
            stop = "provider_error_" + type(exc).__name__
            break
        event = dict(step=step, action=action, usage=adapter.last_usage, meta=adapter.last_response_meta)
        events.append(event)
        tool, args = action["tool"], action["arguments"]
        if tool in {"finish", "escalate"}:
            stop = tool
            break
        patch = tool == "apply_layout_patch" and not args.get("dry_run")
        if patch and mods == 2:
            stop = "modification_limit"
            break
        result = wb.call(tool, args)
        event["observation"] = compact(result)
        if patch and result["ok"]:
            child, = result["artifacts"]
            report = verified(task, Path(child["xml"]).parent, child["hashes"])
            mods += 1
            if report["hard_pass"] and not codes(report):
                targets.append(step)
            event.update(child=child["id"], validated=report)
        history.append({"action": action, "observation": event["observation"]})
    row = dict(task=name, repeat=rep, arm=arm, difficulty=task["difficulty"], events=events,
               target_steps=targets, stop=stop, modifications=mods)
    write_json(dest/"result.json", row)
    return row


if __name__ == "__main__":
    if not DEST.exists():
        prepare()
    reg = read(DEST/"registration.json")
    assert sha(DEST/"inputs.json") == reg["inputs_sha256"] and sha(Path(__file__)) == reg["script_sha256"]
    with ProcessPoolExecutor(max_workers=4) as pool:
        rows = list(pool.map(run, reg["cells"]))
    write_json(DEST/"results.json", rows)
