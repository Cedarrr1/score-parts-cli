"""Synthetic pilot generation, explicit matrices and family-paired summaries."""
from __future__ import annotations
import argparse
import hashlib
import json
import math
import random
from collections import defaultdict
from pathlib import Path
from xml.etree import ElementTree as ET

from .agent import termination_kind, run, action_schema
from .agent_tools import write_json, sha
from . import skill_library as skills


def musical_facts(part):
    """Independent generated-fixture oracle; not based on verifier hashes or findings."""
    def events(element):
        if element.tag == "print":
            return
        yield (element.tag, (element.text or "").strip(), sorted(element.attrib.items()))
        for child in element:
            yield from events(child)
    return list(events(part))


def synthetic_score(family, variant, *, layout=False):
    root = ET.Element("score-partwise", version="4.0")
    ET.SubElement(ET.SubElement(root, "work"), "work-title").text = f"Pilot {family}-{variant}"
    part_list = ET.SubElement(root, "part-list")
    bars = (48 + 16 * (family % 3)) if layout else (4 + family % 7)
    if layout and family == 13 and variant == 0:
        bars = 88
    if layout and family == 15 and variant == 1:
        bars = 240
    rng = random.Random(1000 + family)
    for instrument in range(1, 3):
        part_id = f"P{instrument}"
        declaration = ET.SubElement(part_list, "score-part", id=part_id)
        ET.SubElement(declaration, "part-name").text = "Violin" if family % 3 == 0 else f"Part {instrument}"
        part = ET.SubElement(root, "part", id=part_id)
        for index in range(bars):
            measure = ET.SubElement(part, "measure", number=str(index + (0 if family % 4 == 0 else 1)))
            if index == 0:
                attrs = ET.SubElement(measure, "attributes")
                ET.SubElement(attrs, "divisions").text = "1"
                key = ET.SubElement(attrs, "key")
                ET.SubElement(key, "fifths").text = str(family % 3 - 1)
                meter = ET.SubElement(attrs, "time")
                ET.SubElement(meter, "beats").text = "4"
                ET.SubElement(meter, "beat-type").text = "4"
                clef = ET.SubElement(attrs, "clef")
                ET.SubElement(clef, "sign").text = "G"
                ET.SubElement(clef, "line").text = "2"
                if family % 4 == 1:
                    transpose = ET.SubElement(attrs, "transpose")
                    ET.SubElement(transpose, "diatonic").text = "-1"
                    ET.SubElement(transpose, "chromatic").text = "-2"
                if family % 4 == 2:
                    ET.SubElement(attrs, "staves").text = "2"
            for voice in ([1, 2] if family % 4 == 2 else [1]):
                if voice == 2:
                    ET.SubElement(ET.SubElement(measure, "backup"), "duration").text = "4"
                for beat in range(4):
                    note = ET.SubElement(measure, "note")
                    if index % 7 == 6:
                        ET.SubElement(note, "rest")
                    else:
                        pitch = ET.SubElement(note, "pitch")
                        ET.SubElement(pitch, "step").text = rng.choice(list("CDEFGAB"))
                        ET.SubElement(pitch, "octave").text = str(4 + (beat + variant) % 2)
                    ET.SubElement(note, "duration").text = "1"
                    ET.SubElement(note, "voice").text = str(voice)
                    ET.SubElement(note, "type").text = "quarter"
                    if family % 4 == 2:
                        ET.SubElement(note, "staff").text = str(voice)
    return root


def generate(directory):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=False)
    tasks = []
    for family in range(20):
        for variant in range(2):
            task_id = f"f{family:02d}-v{variant}"
            layout = family >= 12
            root = synthetic_score(family, variant, layout=layout)
            part_id = f"P{variant+1}"
            source = directory / (task_id + ".musicxml")
            ET.ElementTree(root).write(source, encoding="utf-8", xml_declaration=True)
            # Two explicit unsupported selection tasks test correct startup escalation.
            invalid_selection = family in {10, 11} and variant == 1
            expected_part = root.find(f"part[@id='{part_id}']")
            tasks.append({"id": task_id, "family": f"f{family:02d}",
                          "split": "development" if family % 2 == 0 else "evaluation",
                          "kind": "layout" if layout else "extraction", "source": source.name,
                          "source_sha256": sha(source), "part_id": "MISSING" if invalid_selection else part_id,
                          "max_pages": (1 if variant or family == 13 else 12) if layout else None,
                          "initial_layout": {"scale": 70, "margin_mm": 12},
                          "expected": "escalate" if invalid_selection or (layout and variant == 1 and family in {14, 15}) else "deliver",
                          "musical_facts": musical_facts(expected_part)})
    routing = []
    positives = [
        ("Extract the declared P1 part from a full MusicXML score.", ["score-extract"]),
        ("Investigate E_MEASURE_CONTENT after verification failed.", ["qa-triage"]),
        ("A structurally valid part exceeds its requested page count; adjust scale.", ["layout-repair"]),
        ("Extract P2, then diagnose any verifier failures.", ["score-extract", "qa-triage"]),
        ("Diagnose a sparse last page and try a verified geometric repair.", ["qa-triage", "layout-repair"]),
        ("Transcribe a scanned PDF using OMR.", []),
        ("Determine whether a solo passage permits a safe musical page turn.", []),
        ("Split ambiguous divisi voices into separate instrument assignments.", [])]
    paraphrases = [
        ["Export only declared P1 from this two-instrument MusicXML.", "Produce the Viola part using its unique part ID.", "Create separate MusicXML for the chosen existing instrument part.", "Select P2 and retain its musical events in a standalone score.", "Prepare an individual instrumental part from a partwise source."],
        ["Determine why the verifier reports missing measures.", "Classify the evidence behind an E_PART_METADATA failure.", "Investigate a reported octave discrepancy before deciding a remedy.", "Decide whether this verification failure needs human intervention.", "Read the failed structural checks and explain the next action."],
        ["Reduce page count of a structurally verified part by changing engraving density.", "Improve the sparse final page while preserving all music.", "Increase the side margins of a content-verified part with edge ink.", "Try a bounded geometric adjustment on this valid but oversized PDF part.", "Re-render a structurally correct part to satisfy its one-page target."],
        ["Extract P2 and investigate any subsequent fidelity errors.", "Isolate the declared horn part, then diagnose the validation report.", "Create an independent part and classify any structural failures.", "Export the selected instrument and decide how to handle failed checks.", "Prepare P1 MusicXML and triage the resulting verifier evidence."],
        ["Diagnose a geometric warning and apply a verified layout remedy.", "Determine the cause of edge ink, then adjust the allowed margins.", "Classify the page-limit finding and search a bounded engraving fix.", "Assess the sparse-last-page evidence before choosing a density change.", "Investigate these PDF layout warnings and re-render a safe candidate."],
        ["Read notes from a scanned score image.", "Convert a photograph of notation into symbols.", "Recover MusicXML from a PDF containing raster pages.", "Recognize the pitches and durations in this handwritten page.", "Perform optical music recognition on the supplied scan."],
        ["Judge whether a soloist has time to turn a page at this musical passage.", "Find a playable page turn considering tempo and sustained notes.", "Calculate whether the rest before a page turn is long enough in seconds.", "Choose a turn that avoids interrupting a mute change during the solo.", "Assess performance safety at a page break across the repeated section."],
        ["Assign ambiguous divisi notes to separate performers on a shared staff.", "Decide which player owns the a2 passage before splitting it.", "Resolve the unclear staff/layer ownership between two oboists.", "Separate a shared instrument staff whose voice assignments are unspecified.", "Interpret the uncertain ossia ownership for individual players."]]
    for family in range(40):
        _, required = positives[family % len(positives)]
        prompt = paraphrases[family % 8][family // 8]
        for variant in range(2):
            routing.append({"id": f"r{family:02d}-v{variant}", "family": f"r{family:02d}",
                            "split": "development" if (family // 8) % 2 == 0 else "evaluation",
                            "prompt": prompt + (" Report evidence for this rehearsal batch." if variant else ""),
                            "required": required, "optional": [],
                            "forbidden": [n for n in skills.NAMES if n not in required]})
    # Twenty families per split. Variant pairs never cross the boundary.
    for item in routing:
        family = int(item["family"][1:])
        item["split"] = "development" if family < 16 or 32 <= family < 36 else "evaluation"
        # Family-specific context avoids identical prompts in different task families.
        item["prompt"] = f"Batch R{family:02d}, rehearsal {family+1}: " + item["prompt"]
    write_json(directory / "tasks.json", tasks)
    write_json(directory / "routing.json", routing)
    matrix = {"version": 1, "execute": {"tasks": 40, "repeats": 3,
              "arms": ["workflow", "rules", "agent-none", "agent-progressive"], "runs": 480},
              "routing": {"tasks": 80, "repeats": 3, "descriptions": ["D1", "D2", "D3"],
                          "library": ["single", "three"], "runs": 1440},
              "source": "synthetic", "claims": "pilot only; geometry is not musical page-turn safety"}
    matrix["dataset_sha256"] = hashlib.sha256((directory / "tasks.json").read_bytes() + (directory / "routing.json").read_bytes()).hexdigest()
    write_json(directory / "matrix.json", matrix)
    return matrix


def oracle(task, directory, receipt, run_dir):
    """Check actual source, musical events and PDF pages for delivery *and* escalation."""
    try:
        if sha(Path(directory) / task["source"]) != task["source_sha256"]:
            return False
        if task["expected"] == "escalate" and receipt.get("stop_reason") == "input_rejected":
            root = ET.parse(Path(directory) / task["source"]).getroot()
            source_ids = [p.get("id") for p in root.findall("part")]
            return task["part_id"] not in source_ids
        from .evaluation import artifact_evidence, calibration_evidence
        evidence = artifact_evidence(task, directory, receipt, run_dir)
        if not receipt.get("hard_pass"):
            return False
        if task["expected"] == "escalate":
            if receipt["status"] != "escalated" or receipt.get("stop_reason") != "escalated":
                return False
            if task.get("calibration"):
                grid = calibration_evidence(task, directory)
                return (all(r["pages"] > task["max_pages"] for r in grid)
                        and evidence["pages"] > task["max_pages"])
            return task["max_pages"] is not None and evidence["pages"] > task["max_pages"]
        return (receipt["status"] == "awaiting_review" and receipt.get("selected_candidate") is not None
                and (task["max_pages"] is None or evidence["pages"] <= task["max_pages"]))
    except Exception:
        return False


def execute_matrix(dataset, output, *, arms=None, repeats=3, split="evaluation", limit=None, adapter_factory=None, task_ids=None, token_budget=16000, prices=None, variant="D1", load_policy="strict"):
    dataset, output = Path(dataset), Path(output)
    frozen = None
    if (dataset / "freeze.json").exists():
        from .dataset import validate_dataset
        frozen = validate_dataset(dataset)
    if token_budget < 1024 or variant not in {"D1", "D2", "D3"}:
        raise ValueError("Invalid execution budget or description")
    if output.exists():
        raise ValueError("Benchmark output must be a new directory")
    tasks = json.loads((dataset / "tasks.json").read_text(encoding="utf-8"))
    tasks = [t for t in tasks if split == "all" or t["split"] == split]
    if task_ids:
        if not set(task_ids) <= {t["id"] for t in tasks}:
            raise ValueError("Task selection must exist in the chosen split")
        tasks = [t for t in tasks if t["id"] in task_ids]
    if limit:
        tasks = tasks[:limit]
    arms = arms or ["workflow", "rules", "agent-none", "agent-progressive"]
    if not set(arms) <= {"workflow", "rules", "agent-none", "agent-progressive", "agent-progressive-ack"}:
        raise ValueError("Unknown benchmark arm")
    if repeats < 1:
        raise ValueError("repeats must be positive")
    model_configuration = None
    if any(a.startswith("agent") for a in arms):
        if adapter_factory is None:
            from .model_adapter import APIController
            adapter_factory = APIController
        model_configuration = getattr(adapter_factory(), "configuration", None)
        from .dataset import validate_model_configuration
        validate_model_configuration(dataset, model_configuration)
    def configured_adapter():
        adapter = adapter_factory()
        configuration = getattr(adapter, "configuration", None)
        from .dataset import validate_model_configuration
        validate_model_configuration(dataset, configuration)
        if configuration != model_configuration:
            raise ValueError("Model configuration changed within experiment")
        return adapter
    output.mkdir(parents=True)
    write_json(output / "experiment.json", {"dataset_sha256": sha(dataset / "tasks.json"), "arms": arms,
               "split": split, "repeats": repeats, "task_ids": [t["id"] for t in tasks],
               "frozen_dataset": frozen, "token_budget": token_budget, "prices": prices, "description": variant, "load_policy": load_policy, "model_configuration": model_configuration})
    rows = []
    for task in tasks:
        for arm in arms:
            for repeat in range(repeats):
                run_dir = output / f"{task['id']}-{arm}-{repeat}"
                try:
                    receipt = run(dataset / task["source"], task["part_id"], run_dir,
                                  controller="agent" if arm.startswith("agent") else arm,
                                  skill_mode="progressive" if arm.startswith("agent-progressive") else "none",
                                  adapter=configured_adapter() if arm.startswith("agent") else None,
                                  max_pages=task["max_pages"], initial_layout=task["initial_layout"],
                                  task_id=task["id"], repeat=repeat, token_budget=token_budget, prices=prices, variant=variant,
                                  load_policy="idempotent" if arm == "agent-progressive-ack" else load_policy)
                except ValueError as error:
                    # Only explicit task/input rejection is a correct startup escalation.
                    if not str(error).startswith(("E_PART_SET:", "E_PART_IDENTITY:")):
                        raise
                    run_dir.mkdir(parents=True, exist_ok=True)
                    receipt = {"status": "escalated", "stop_reason": "input_rejected", "error": str(error)}
                    write_json(run_dir / "receipt.json", receipt)
                row = {"task_id": task["id"], "family": task["family"], "split": task["split"],
                       "kind": task["kind"], "difficulty": task.get("difficulty", task["kind"]),
                       "arm": arm, "repeat": repeat, "success": oracle(task, dataset, receipt, run_dir),
                       "expected": task["expected"], "status": receipt["status"],
                       "hard_pass": receipt.get("hard_pass", False), "cost_usd": receipt.get("cost_usd"),
                       "wall_ms": receipt.get("wall_ms"), "usage": receipt.get("usage"),
                       "domain_calls": receipt.get("domain_calls"), "stop_reason": receipt.get("stop_reason"),
                       "termination_kind": receipt.get("termination_kind", termination_kind(receipt.get("stop_reason"))),
                       "model_initiated_escalation": receipt.get("model_initiated_escalation", False),
                       "load_acknowledgments": receipt.get("load_acknowledgments", 0)}
                if task.get("calibration") and receipt.get("artifacts"):
                    try:
                        from .evaluation import artifact_evidence, calibration_evidence
                        evidence = artifact_evidence(task, dataset, receipt, run_dir)
                        grid = calibration_evidence(task, dataset)
                        initial = next(r for r in grid if r["scale"] == task["initial_layout"]["scale"] and r["margin_mm"] == task["initial_layout"]["margin_mm"])
                        minimum = min(r["pages"] for r in grid)
                        row.update(pages=evidence["pages"], initial_pages=initial["pages"], grid_min_pages=minimum,
                                   page_regret=evidence["pages"]-minimum,
                                   page_excess=max(0,evidence["pages"]-task["max_pages"]),
                                   improved_from_initial=evidence["pages"] < initial["pages"])
                    except Exception:
                        row["independent_artifact_error"] = True
                rows.append(row)
                with (output / "results.jsonl").open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps(row) + "\n")
    summary = summarize(rows)
    write_json(output / "summary.json", summary)
    return summary


def summarize(rows, bootstrap_samples=10000):
    groups = defaultdict(list)
    for row in rows:
        groups[(row["arm"], row["task_id"])].append(row)
    estimates = []
    for (arm, task), group in groups.items():
        s, n = sum(r["success"] for r in group), len(group)
        estimates.append({"arm": arm, "task": task, "family": group[0]["family"],
                          "difficulty": group[0].get("difficulty", "legacy"), "pass1": s/n, "pass3": math.comb(s, 3)/math.comb(n, 3) if n >= 3 else None})
    summary = {"arms": {}, "paired_differences": [], "note": "pilot; bootstrap clusters by source family"}
    arms = sorted({e["arm"] for e in estimates})
    for arm in arms:
        selected = [e for e in estimates if e["arm"] == arm]
        pass3 = [e["pass3"] for e in selected if e["pass3"] is not None]
        arm_rows = [r for r in rows if r["arm"] == arm]
        escalation_rows = [r for r in arm_rows if r.get("expected") == "escalate"]
        known_costs = [r["cost_usd"] for r in arm_rows if r.get("cost_usd") is not None]
        known_times = [r["wall_ms"] for r in arm_rows if r.get("wall_ms") is not None]
        summary["arms"][arm] = {"tasks": len(selected), "pass@1": sum(e["pass1"] for e in selected)/len(selected),
                                "pass^3": sum(pass3)/len(pass3) if pass3 else None,
                                "correct_escalation_rate": sum(r["success"] for r in escalation_rows)/len(escalation_rows) if escalation_rows else None,
                                "model_correct_escalation_rate": (sum(r["success"] and r.get("model_initiated_escalation", False) for r in escalation_rows)/len(escalation_rows)) if escalation_rows else None,
                                "termination_counts": {kind: sum(r.get("termination_kind", termination_kind(r.get("stop_reason"))) == kind for r in arm_rows) for kind in ("model_escalation", "controller_escalation", "budget_stop", "runtime_stop", "execution_error", "input_rejection", "completed")},
                                "mean_wall_ms": sum(known_times)/len(known_times) if known_times else None,
                                "cost_usd": sum(known_costs) if len(known_costs) == len(arm_rows) else None}
    summary["by_difficulty"] = {}
    for difficulty in sorted({e["difficulty"] for e in estimates}):
        summary["by_difficulty"][difficulty] = {}
        for arm in arms:
            selected = [e for e in estimates if e["arm"] == arm and e["difficulty"] == difficulty]
            if not selected:
                continue
            pass3 = [e["pass3"] for e in selected if e["pass3"] is not None]
            subset = [r for r in rows if r["arm"] == arm and r.get("difficulty", "legacy") == difficulty]
            regrets = [r["page_regret"] for r in subset if "page_regret" in r]
            summary["by_difficulty"][difficulty][arm] = {"tasks": len(selected),
                "pass@1": sum(e["pass1"] for e in selected)/len(selected),
                "pass^3": sum(pass3)/len(pass3) if pass3 else None,
                "mean_page_regret": sum(regrets)/len(regrets) if regrets else None,
                "budget_stops": sum(r.get("termination_kind") == "budget_stop" for r in subset)}
    for left in arms:
        for right in arms:
            if left >= right:
                continue
            a = {e["task"]: e for e in estimates if e["arm"] == left}
            b = {e["task"]: e for e in estimates if e["arm"] == right}
            clusters = defaultdict(list)
            for task in a.keys() & b.keys():
                clusters[a[task]["family"]].append(b[task]["pass1"]-a[task]["pass1"])
            if not clusters:
                continue
            family_values = list(clusters.values())
            rng = random.Random(20261124)
            samples = []
            for _ in range(bootstrap_samples):
                selected = [rng.choice(family_values) for _ in family_values]
                values = [v for family in selected for v in family]
                samples.append(sum(values)/len(values))
            samples.sort()
            differences = [v for family in family_values for v in family]
            left_runs = {(r["task_id"], r.get("repeat", 0)): r for r in rows if r["arm"] == left}
            right_runs = {(r["task_id"], r.get("repeat", 0)): r for r in rows if r["arm"] == right}
            matched = left_runs.keys() & right_runs.keys()
            regressions = sum(left_runs[k]["success"] and not right_runs[k]["success"] for k in matched)
            gains = sum(not left_runs[k]["success"] and right_runs[k]["success"] for k in matched)
            summary["paired_differences"].append({"left": left, "right": right,
                "regression_rate_right_vs_left": regressions/len(matched) if matched else None,
                "gain_rate_right_vs_left": gains/len(matched) if matched else None,
                "delta_right_minus_left": sum(differences)/len(differences),
                "ci95": [samples[int(.025*bootstrap_samples)], samples[min(bootstrap_samples-1, int(.975*bootstrap_samples))]],
                "families": len(clusters)})
    return summary


def routing_matrix(dataset, output, *, repeats=3, split="evaluation", limit=None, adapter_factory=None, variants=("D1", "D2", "D3"), libraries=("single", "three"), token_budget=16000, prices=None, routing_policy="legacy"):
    from .model_adapter import APIController
    if routing_policy not in {"legacy", "scope"}:
        raise ValueError("Invalid routing policy")
    if repeats < 1 or token_budget < 1024 or not variants or not libraries or not set(variants) <= {"D1", "D2", "D3"} or not set(libraries) <= {"single", "three"}:
        raise ValueError("Invalid routing matrix")
    frozen = None
    if (Path(dataset) / "freeze.json").exists():
        from .dataset import validate_dataset
        frozen = validate_dataset(dataset)
    factory = adapter_factory or APIController
    configuration = getattr(factory(), "configuration", None)
    from .dataset import validate_model_configuration
    validate_model_configuration(dataset, configuration)
    tasks = json.loads((Path(dataset) / "routing.json").read_text(encoding="utf-8"))
    tasks = [t for t in tasks if split == "all" or t["split"] == split]
    if limit:
        tasks = tasks[:limit]
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    write_json(output / "experiment.json", {"dataset_sha256": sha(Path(dataset) / "routing.json"),
               "split": split, "repeats": repeats, "task_ids": [t["id"] for t in tasks],
               "descriptions": list(variants), "library": list(libraries),
               "frozen_dataset": frozen, "token_budget": token_budget, "prices": prices, "model_configuration": configuration,
               "skill_sha256": skills.fingerprint(), "routing_policy": routing_policy})
    rows = []
    for task in tasks:
        for variant in variants:
            for library in libraries:
                for repeat in range(repeats):
                    # Oracle single-skill condition is not an autonomous selection score.
                    names = list(task["required"][:1]) or [skills.NAMES[int(hashlib.sha256(task["id"].encode()).hexdigest(), 16) % 3]]
                    if library == "three":
                        names = list(skills.NAMES)
                    random.Random(task["id"] + str(repeat)).shuffle(names)
                    tool = action_schema("select_skills", {"names": {"type": "array", "uniqueItems": True,
                                          "items": {"type": "string", "enum": names}}}, ["names"],
                                          "Select applicable skills to load, or an empty list for unsupported requests.")
                    adapter = factory()
                    validate_model_configuration(dataset, getattr(adapter, "configuration", None))
                    if getattr(adapter, "configuration", None) != configuration:
                        raise ValueError("Model configuration changed within experiment")
                    scope = ("Available operations are declared-part extraction, diagnosis of actual verifier findings, and geometric re-rendering. "
                             "OMR, deciding shared-staff ownership, changing musical notes or transposition, and judging playable page turns are unsupported. "
                             "If the requested outcome is entirely unsupported, select []. A skill that only sounds related cannot perform it. "
                             "For mixed requests select only supported requested stages; do not add extraction when a part already exists. "
                             if routing_policy == "scope" else "")
                    history = [{"system": scope + "Choose skills using this index: " + json.dumps(skills.index(variant, names))},
                               {"task": task["prompt"]}]
                    usage = None
                    action = None
                    error = None
                    try:
                        payload_bytes = len(json.dumps(history, ensure_ascii=False).encode()) + len(json.dumps([tool]).encode())
                        if getattr(adapter, "model", None) != "replay" and payload_bytes + 1024 > token_budget:
                            raise ValueError("Routing token allowance too small")
                        action = adapter.next_action(history, [tool], min(512, token_budget))
                        measured = getattr(adapter, "last_usage", None)
                        if measured and measured["tokens_in"] + measured["tokens_out"] > token_budget:
                            raise ValueError("Routing token budget exceeded")
                        selected = action["arguments"]["names"]
                        if action["tool"] != "select_skills" or not isinstance(selected, list) or any(n not in names for n in selected) or len(selected) != len(set(selected)):
                            raise ValueError("Invalid skill selection")
                    except Exception as exc:
                        selected = []
                        error = str(exc)
                    usage = getattr(adapter, "last_usage", None)
                    required = set(task["required"]) & set(names)
                    forbidden = set(task["forbidden"]) & set(names)
                    cost = None
                    if usage and prices and usage["cache_read"] is not None:
                        cost = ((usage["tokens_in"]-usage["cache_read"])*prices["input"] + usage["cache_read"]*prices["cached"] + usage["tokens_out"]*prices["output"])/1e6
                    trace_id = f"{task['id']}-{variant}-{library}-{repeat}"
                    write_json(output / (trace_id + ".json"), {"history": history, "tool": tool, "action": action,
                               "usage": usage, "error": error, "model_configuration": getattr(adapter, "configuration", None)})
                    row = {"task_id": task["id"], "family": task["family"], "split": task["split"],
                           "variant": variant, "library": library, "repeat": repeat, "routing_policy": routing_policy,
                           "difficulty": task.get("difficulty", "legacy"),
                           "model": getattr(adapter, "model", None), "contrast_group": task.get("contrast_group"), "exposed": names,
                           "selected": selected, "loaded": [n for n in selected if skills.body(n)], "required": sorted(required),
                           "forbidden": sorted(forbidden), "optional": task["optional"],
                           "exact": error is None and required <= set(selected) and not (forbidden & set(selected)),
                           "error": error, "usage": usage, "cost_usd": cost,
                           "skill_sha256": skills.fingerprint(), "compliance": "not_measured", "execution": "not_measured"}
                    rows.append(row)
                    with (output / "routing-results.jsonl").open("a", encoding="utf-8") as stream:
                        stream.write(json.dumps(row) + "\n")
    summary = {}
    for variant in variants:
        for library in libraries:
            subset = [r for r in rows if r["variant"] == variant and r["library"] == library]
            per_skill = {}
            for name in skills.NAMES:
                counts = dict(tp=0, fp=0, fn=0, tn=0)
                for row in subset:
                    if name not in row["exposed"] or name in row["optional"]:
                        continue
                    positive, triggered = name in row["required"], name in row["selected"]
                    counts["tp" if positive and triggered else "fn" if positive else "fp" if triggered else "tn"] += 1
                tp, fp, fn = counts["tp"], counts["fp"], counts["fn"]
                per_skill[name] = {**counts, "precision": tp/(tp+fp) if tp+fp else 0,
                                   "recall": tp/(tp+fn) if tp+fn else 0,
                                   "f1": 2*tp/(2*tp+fp+fn) if 2*tp+fp+fn else 0}
            summary[f"{variant}-{library}"] = {"per_skill": per_skill,
                 "macro_f1": sum(v["f1"] for v in per_skill.values())/len(per_skill),
                 "exact": sum(r["exact"] for r in subset)/len(subset) if subset else None,
                 "errors": sum(r["error"] is not None for r in subset),
                 "cost_usd": sum(r["cost_usd"] for r in subset) if subset and all(r["cost_usd"] is not None for r in subset) else None}
    write_json(output / "summary.json", summary)
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(prog="score-parts-bench")
    sub = parser.add_subparsers(dest="command", required=True)
    generate_parser = sub.add_parser("generate")
    generate_parser.add_argument("--output", type=Path, required=True)
    for name in ("freeze", "validate"):
        child = sub.add_parser(name)
        child.add_argument("--dataset", type=Path, required=True)
        if name == "validate":
            child.add_argument("--data-only", action="store_true", help="Historical data audit only; never enables execution under a changed runtime")
    for name in ("execute", "routing"):
        child = sub.add_parser(name)
        child.add_argument("--dataset", type=Path, required=True)
        child.add_argument("--output", type=Path, required=True)
        child.add_argument("--split", choices=("development", "evaluation", "all"), default="evaluation")
        child.add_argument("--repeats", type=int, default=3)
        child.add_argument("--limit", type=int)
        child.add_argument("--token-budget", type=int, default=16000)
        child.add_argument("--prices", type=Path)
        if name == "routing":
            child.add_argument("--routing-policy", choices=("legacy", "scope"), default="legacy")
            child.add_argument("--descriptions", nargs="+", choices=("D1", "D2", "D3"), default=["D1", "D2", "D3"])
            child.add_argument("--libraries", nargs="+", choices=("single", "three"), default=["single", "three"])
        if name == "execute":
            child.add_argument("--load-policy", choices=("strict", "idempotent"), default="strict")
            child.add_argument("--arms", nargs="+", default=None)
            child.add_argument("--description", choices=("D1", "D2", "D3"), default="D1")
            child.add_argument("--task", action="append", help="Select task IDs within the chosen split")
    args = parser.parse_args(argv)
    try:
        if args.command in {"freeze", "validate"}:
            from .dataset import freeze_dataset, validate_dataset
            result = freeze_dataset(args.dataset) if args.command == "freeze" else validate_dataset(args.dataset, check_runtime=not args.data_only)
        elif args.command == "generate":
            result = generate(args.output)
        else:
            if args.repeats < 1 or args.limit is not None and args.limit < 1:
                parser.error("repeats and limit must be positive")
            prices = json.loads(args.prices.read_text(encoding="utf-8")) if args.prices else None
            if prices is not None and (set(prices) != {"input", "cached", "output"} or any(type(v) not in (int, float) or not math.isfinite(v) or v < 0 for v in prices.values())):
                raise ValueError("Prices must be nonnegative finite input/cached/output USD per million tokens")
            options = dict(repeats=args.repeats, split=args.split, limit=args.limit, token_budget=args.token_budget, prices=prices)
            result = execute_matrix(args.dataset, args.output, arms=args.arms, task_ids=args.task, variant=args.description, load_policy=args.load_policy, **options) if args.command == "execute" else routing_matrix(args.dataset, args.output, variants=args.descriptions, libraries=args.libraries, routing_policy=args.routing_policy, **options)
        print(json.dumps(result, indent=2))
        return 0
    except Exception as error:
        parser.exit(2, f"Error: {error}\n")


if __name__ == "__main__":
    raise SystemExit(main())
