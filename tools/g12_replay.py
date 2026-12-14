"""Offline parity checks. No model requests and no writes to G7f/G11."""
from dataclasses import asdict
from collections import Counter

from g7f import OUT, read, save, sha, local_request, model_context, action_of
from g11_faults import (CASES, trial, WithoutIdempotence, WithoutPermission,
                        WithoutPhase, WithoutRevision)
from score_parts.task_controller import TaskController
from score_parts.task_memory import verify_file, verify_dependencies

DEST = OUT.parent / "g12"


def replay(case):
    work = case["id"]
    directory = OUT / work
    index = {ref["event"]: ref for ref in case["refs"]}
    rows = read(directory / "audit.json")["rows"]
    ctl = TaskController(rows[0]["part"]["id"])
    before = read(OUT / f"{work}-tool-trace.json")
    trace = []
    for i, (turn, old) in enumerate(zip(case["turns"], before, strict=True)):
        text = turn["q"]
        ctl.draft(text)
        bindings = {}
        if local_request(text):
            ctl.rule(text)
        else:
            context = model_context(text, index.values())
            cached = read(OUT / f"{work}-{i}-1.json")
            if cached["observation"] != context:
                raise ValueError(f"Changed observation at {work}/{i}")
            proposal = ctl.propose(ctl.revision, context, action_of(cached, True),
                                   lambda key: verify_file(directory, index[key]))
            bindings = dict(proposal.bindings)
            ctl.confirm(proposal)
        goal = asdict(ctl.state.goal)
        verify_dependencies(directory, index, ctl.state.origins, goal)
        choices, _ = ctl.solve(rows, complete=True)
        pdf = None
        if choices:
            ticket = ctl.authorize(ctl.revision, choices[0], rows, complete=True)
            pdf = sha(directory / ticket.file)
            if pdf != ticket.sha:
                raise ValueError("Changed candidate PDF")
        passed = (bindings == turn["binding"] == old["bindings"]
                  and goal == turn["goal"] == old["state"] and pdf == old["pdf"] == old["expected"])
        trace.append(dict(work=work, turn=i+1, passed=passed, pdf=pdf, goal=goal,
                          origins=ctl.state.origins, needed=old["needed"]))
    return trace


def main():
    DEST.mkdir(exist_ok=True)
    baseline = read(DEST / "baseline.json")
    for name, item in baseline.items():
        if sha(OUT.parent.parent / name.replace(chr(92), "/")) != item["sha256"]:
            raise ValueError("Baseline changed: " + name)
    cases = read(OUT / "plan.json")["cases"]
    groups = [replay(case) for case in cases]
    traces = sum(groups, [])
    works = read(OUT / "works.json")
    trials = [r for w in works for c in CASES if (r := trial(w, c))]
    old = read(OUT.parent / "g11" / "summary.json")["trials"]
    def results(items):
        return {(t["work"], t["case"]): (t["passed"], t["writes"]) for t in items}
    ablations = {}
    for cls in (WithoutPhase, WithoutPermission, WithoutRevision, WithoutIdempotence):
        ablations[cls.__name__] = dict(Counter(c for w in works for c in CASES
                                              if (t := trial(w, c, cls)) and not t["passed"]))
    summary = dict(sessions=sum(all(t["passed"] for t in g) for g in groups),
                   turns=sum(t["passed"] for t in traces), final=sum(bool(g[-1]["pdf"])
                   and g[-1]["passed"] for g in groups), fallback=sum(t["needed"] and t["passed"]
                   for t in traces), guards=sum(t["passed"] for t in trials),
                   guard_parity=results(trials) == results(old), ablations=ablations,
                   ablation_parity=ablations == read(OUT.parent / "g11" / "ablations.json"))
    save(DEST / "replay.json", dict(traces=traces, trials=trials))
    save(DEST / "summary.json", summary)
    print(summary)
    if not (len(groups) == summary["sessions"] == summary["final"] == 20
            and summary["turns"] == 160 and summary["guards"] == 257
            and summary["guard_parity"] and summary["ablation_parity"]):
        raise SystemExit("Replay mismatch")


if __name__ == "__main__":
    main()

