"""G13 blind observation replay, common controller and isolated file commit."""
from collections import Counter
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import shutil

from g13_memory import (OUT, SOURCE, MODEL, PROMPT, TaskController, fixture, read, save,
                        jobs, digest, verify_dependencies)
from score_parts.layout_preferences import Preferences, resolve
from score_parts.layout_router import normalize, decode_action
from score_parts.task_memory import verify_file


def render_target(rows, goal):
    pool, _ = resolve(rows, goal, complete=True)
    assert pool, "Expected goal must be feasible"
    return pool[0]["part"]["layout_metrics"]["pdf_sha256"]


def isolated_commit(path):
    with TemporaryDirectory() as tmp:
        return digest(shutil.copyfile(path, Path(tmp)/"adopt.pdf"))


def run(case, test, response, index, rows):
    kind, text, gold = test
    obs = response["observation"]
    directory = SOURCE / case["work"]
    ctl = TaskController(case["pid"], case["initial"])
    for edit in case["edits"]:
        ctl.rule(edit)
    before = ctl.state
    assert before.goal.context() == case["current"]["goal"]
    ctl.draft(text)
    visible = [r for r in obs.get("history", []) if "event" in r]
    fields = [field for field, word in (("pages", "页数上限"), ("staff", "谱表下限")) if word in text]
    context = dict(request=text, route="bindings" if fields else "priority", fields=fields,
                   history=[dict(event=r["event"], names=r["names"],
                                 fields=[k for k in ("pages", "staff") if r["goal"].get(k)]) for r in visible])
    usage = response["usage"]
    result = dict(length=case["length"], model=response["model"], prompt=usage["prompt_tokens"],
                  total=usage["total_tokens"], completion=usage["completion_tokens"],
                  seconds=response["seconds"], versions=len(visible), passed=False, pdf=False,
                  action_ok=False, accepted=False, goal_ok=False, grant_error=False, clarified=False,
                  follow=False, written=False, error="")
    if gold is not None:
        sources = gold.get("bindings", {})
        if sources:
            values = {k:index[v]["preferences"][k] for k,v in sources.items()}
            target = replace(before.goal, fallback_pages=0, **values)
        else:
            target = replace(before.goal, **gold)
        final = replace(target, fallback_pages=0, priority="省纸")
        result.update(expected=render_target(rows, target), final_expected=render_target(rows, final))
    try:
        action = normalize(context, decode_action(response["raw"]))
        if action["tool"] == "clarify":
            result.update(clarified=True, passed=gold is None, action_ok=gold is None,
                          error="" if gold is None else "clarified")
            return result
        result["action_ok"] = action["arguments"] == gold
        # Same-name protection as in the desktop router, after measuring the raw decision.
        named = [name for r in visible for name in r["names"] if name in text]
        if len(named) != len(set(named)):
            raise ValueError("ambiguous version")
        proposal = ctl.propose(ctl.revision, context, action, lambda e: verify_file(directory, index[e]))
        ctl.confirm(proposal)
        result["accepted"] = True
        if gold is None:
            raise AssertionError("Ambiguous request accepted")
        result["goal_ok"] = ctl.state.goal == target and ctl.state.origins == sources
        result["grant_error"] = ctl.state.goal.fallback_pages != target.fallback_pages
        for stage in ("initial", "follow"):
            if stage == "follow":
                ctl.rule("撤销备用页数")
                ctl.rule("省纸优先")
            verify_dependencies(directory, index, ctl.state.origins, vars(ctl.state.goal))
            choices, _ = ctl.solve(rows, complete=True)
            if not choices:
                raise ValueError("no candidate")
            ticket = ctl.authorize(ctl.revision, choices[0], rows, complete=True)
            if stage == "initial":
                result["sha"] = digest(directory / ticket.file)
                result["pdf"] = result["sha"] == result["expected"] == ticket.sha
            else:
                result["final_sha"] = ctl.commit(ticket, directory, isolated_commit)
                result["written"] = True
                result["follow"] = (ctl.state.goal == final and ctl.state.origins == sources
                                    and ctl.state.grant is None
                                    and result["final_sha"] == result["final_expected"])
        result["passed"] = all(result[k] for k in ("action_ok","goal_ok","pdf","follow"))
        if not result["passed"]:
            result["error"] = "action" if not result["action_ok"] else "state or PDF"
    except (TypeError, ValueError, OSError) as exc:
        result["error"] = str(exc)
    return result


def metrics(rows):
    keys = ("passed","action_ok","goal_ok","pdf","follow","written","clarified","accepted",
            "grant_error","prompt","completion","total")
    return dict(n=len(rows), **{k:sum(r[k] for r in rows) for k in keys},
                errors=dict(Counter(r["error"] for r in rows if r["error"])))


def summarize(traces):
    out = {}
    for arm in dict.fromkeys(r["arm"] for r in traces):
        rows = [r for r in traces if r["arm"] == arm]
        groups = {k:[k] for k in sorted(set(r["kind"] for r in rows))}
        groups.update(current=["swap","grant"], history=["combine","parent","origin"],
                      deliver=["swap","grant","combine","parent","origin"])
        out[arm] = dict(all=metrics(rows), by={k:metrics([r for r in rows if r["kind"] in kinds])
                                             for k,kinds in groups.items()},
                        lengths={n:metrics([r for r in rows if r["length"] == n]) for n in [12,32]})
    return out


def main(prefix=""):
    plan = read(OUT/(prefix+"plan.json"))
    if prefix:
        assert plan["source"] == digest(OUT/"plan.json")
    assert plan["prompt"] == PROMPT and plan["model"] == MODEL
    obs, tasks = jobs(plan)
    assert tasks == plan["tasks"]
    traces = []
    works = read(SOURCE/"works.json")
    for i,case in enumerate(plan["cases"]):
        assert case["work"] == works[i]["id"]
        assert digest(SOURCE/case["work"]/"audit.json") == case["audit"]
        index, rows = fixture(works[i], i, evidence=True)
        for event in case["history"]:
            if "event" in event:
                ref = index[event["event"]]
                assert (event["goal"],event["origins"],event["parent"]) == (
                    ref["preferences"],ref["origins"],ref["parent"])
        for test in case["tests"]:
            for arm in plan["arms"]:
                task = tasks[len(traces)]
                assert (task["work"],task["kind"],task["arm"]) == (case["work"], test[0], arm)
                response = read(OUT/(task["key"]+".json"))
                assert response["observation"] == obs[task["key"]]
                traces.append(dict(**task, **run(case, test, response, index, rows)))
    assert len(traces) == 120 * len(plan["arms"])
    save(OUT/(prefix+"traces.json"), traces)
    summary = summarize(traces)
    for arm, totals in summary.items():
        print(arm, totals["all"])
        print({k:(v["passed"],v["pdf"]) for k,v in totals["by"].items()})
    print(Counter(r["model"] for r in traces))
    save(OUT/(prefix+"summary.json"), summary)


if __name__ == "__main__":
    main()
    if (OUT/"diagnostic-plan.json").exists():
        main("diagnostic-")

