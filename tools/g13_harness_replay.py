"""Post-hoc desktop harness regression on the four changed G13 tasks. No API."""
from dataclasses import replace
from g13_memory import OUT, SOURCE, read, save, fixture, verify_dependencies, TaskController, digest
from g13_report import render_target, isolated_commit
from score_parts.task_memory import verify_file


def main():
    plan = read(OUT / "plan.json")
    baseline = {(r["work"], r["kind"]):r for r in read(OUT/"traces.json") if r["arm"]=="graph"}
    results = []
    for i, work in enumerate(read(SOURCE/"works.json")):
        case = plan["cases"][i]
        root = SOURCE / work["id"]
        assert work["id"] == case["work"] and digest(root/"audit.json") == case["audit"]
        index, rows = fixture(work, i, evidence=True)
        for kind, text, gold in case["tests"]:
            if kind not in ("parent", "origin", "grant", "swap"):
                continue
            ctl = TaskController(case["pid"], case["initial"])
            for edit in case["edits"]:
                ctl.rule(edit)
            before = ctl.state
            ctl.draft(text)
            proposal = ctl.local_proposal(index.values(), lambda key: verify_file(root,index[key]))
            assert proposal and ctl.state.goal == before.goal
            ctl.confirm(proposal)
            # Only after the action is fixed, consult the labels and frozen G13 target.
            old = baseline[(work["id"],kind)]
            sources = gold.get("bindings", {})
            if sources:
                values = {k:index[e]["preferences"][k] for k,e in sources.items()}
                target = replace(before.goal, fallback_pages=0, **values)
            else:
                target = replace(before.goal, **gold)
            ok = ctl.state.goal == target and ctl.state.origins == sources
            for step in ("expected", "final_expected"):
                if step == "final_expected":
                    ctl.rule("撤销备用页数")
                    ctl.rule("省纸优先")
                    target = replace(target, fallback_pages=0, priority="省纸")
                assert render_target(rows,target) == old[step]
                verify_dependencies(root, index, ctl.state.origins, vars(ctl.state.goal))
                choices, _ = ctl.solve(rows, complete=True)
                ticket = ctl.authorize(ctl.revision, choices[0], rows, complete=True)
                sha = (digest(root / ticket.file) if step=="expected"
                       else ctl.commit(ticket, root, isolated_commit))
                ok &= (target == ctl.state.goal and sources == ctl.state.origins
                       and sha == ticket.sha == old[step])
            results.append(dict(work=work["id"], kind=kind, passed=ok,
                                old=old["passed"], path=proposal.relation_path))
    summary = {}
    for kind in ("parent","origin","swap","grant"):
        group = [r for r in results if r["kind"]==kind]
        summary[kind] = dict(n=len(group), old=sum(r["old"] for r in group),
                             passed=sum(r["passed"] for r in group))
    print(summary)
    save(OUT/"harness-replay.json",dict(summary=summary,traces=results))
    assert len(results)==80 and all(r["passed"] for r in results)


if __name__ == "__main__":
    main()

