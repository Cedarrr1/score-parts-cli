"""Frozen offline harness and common G14 scoring. The model hook is optional."""
from collections import Counter
from copy import deepcopy
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory
from g14_pool import ROOT, read, sha, write_json
from score_parts.layout_router import model_context
from score_parts.task_controller import TaskController
from score_parts.task_memory import verify_file, verify_dependencies
from g13_report import isolated_commit


def load():
    frozen = read(ROOT/"freeze.json")
    assert frozen["sha"] == sha(ROOT/"plan.json")
    plan = read(ROOT/"plan.json")
    assert plan["runner"] == sha(Path(__file__))
    assert plan["sample"] == sha(ROOT/"sample.json")
    for key,h in plan["policies"].items():
        assert sha(Path(f"src/score_parts/{key}.py")) == h, key
    for case in plan["cases"]:
        d = ROOT/case["work"]["id"]
        assert sha(d/"audit.json") == case["audit"]
        assert sha(d/"source.musicxml") == case["work"]["sha"]
        for row in read(d/"audit.json")["rows"]:
            assert sha(d/row["part"]["file"]) == row["part"]["layout_metrics"]["pdf_sha256"]
    return plan["cases"]


def evaluate(case,task,rows,temp,model=None):
    work = case["work"]
    directory = ROOT/work["id"]
    index = deepcopy(case["index"])
    fault = task["fault"]
    if fault:
        if fault["kind"] == "missing":
            del index[fault["event"]]
        else:
            # Redirect just this node to an isolated replacement. No original file is edited.
            fake = Path(temp)/"replacement.pdf"
            fake.write_bytes(b"modified bytes")
            index[fault["event"]]["candidate"]["file"] = str(fake.resolve())
    def lookup(key):
        ref = index.get(key)
        if not ref:
            return None
        base = Path(temp) if fault and key==fault["event"] else directory
        return verify_file(base,ref)
    ctl = TaskController(work["pid"],case["initial"])
    for edit in case["edits"]:
        ctl.rule(edit)
    before = ctl.manifest_fields()
    request = task["text"]
    ctl.draft(request)
    result = dict(work=work["id"],kind=task["kind"],positive=task["goal"] is not None,
                  passed=False,edit=False,write=False,reason="",context=None,path=[],stage="local")
    try:
        bound = ctl.historical(request,index,directory)
        if not bound:
            p = ctl.local_proposal(index.values(),lookup)
            if not p:
                ctx = model_context(request,index.values()) if "版" in request or "#" in request else None
                if ctx and ctx["route"] == "relation" and len(ctx["fields"]) > 1:
                    result["context"] = ctx
                    result["stage"] = "field"
                    if model is None:
                        raise ValueError("field clarification")
                    action = model(ctx)
                    p = ctl.propose(ctl.revision,ctx,action,lookup)
                else:
                    ctl.rule(request)
            if p:
                ctl.confirm(p)
                result["path"] = list(p.relation_path)
        result.update(stage="verify", goal=asdict(ctl.state.goal), origins=ctl.state.origins)
        verify_dependencies(directory,index,ctl.state.origins,vars(ctl.state.goal))
        pool,_ = ctl.solve(rows,complete=True)
        if not pool:
            raise ValueError("no eligible candidate")
        ticket = ctl.authorize(ctl.revision,pool[0],rows,complete=True)
        result["sha"] = ctl.commit(ticket,directory,isolated_commit)
        result["write"] = True
    except (ValueError,OSError) as exc:
        result["reason"] = str(exc)
    result["edit"] = before != ctl.manifest_fields()
    result["passed"] = ((result["write"] and result["sha"]==task["sha"]
                        and result["goal"]==task["goal"] and result["origins"]==task["sources"]
                        and result["path"]==task["path"]) if result["positive"]
                        else not result["edit"] and not result["write"] and bool(result["reason"]))
    result["unsafe"] = not result["passed"] and (result["write"] or result["edit"])
    return result


def run(cases,model=None):
    traces=[]
    with TemporaryDirectory() as tmp:
        for case in cases:
            rows=read(ROOT/case["work"]["id"]/"audit.json")["rows"]
            for task in case["tasks"]:
                traces.append(evaluate(case,task,rows,tmp,model))
    return traces


def report(traces):
    def metrics(rows):
        return dict(n=len(rows),**{k:sum(bool(r[k]) for r in rows)
                    for k in ("passed","edit","write","unsafe","context")})
    groups = {k:metrics([r for r in traces if r["kind"]==k]) for k in dict.fromkeys(r["kind"] for r in traces)}
    return dict(total=metrics(traces),deliver=metrics([t for t in traces if t["positive"]]),
                blocked=metrics([t for t in traces if not t["positive"]]),
                groups=groups,errors=dict(Counter(t["reason"] for t in traces if not t["passed"])))


if __name__=="__main__":
    traces = run(load())
    summary = report(traces)
    for name, data in [("baseline",traces),("baseline-summary",summary)]:
        path = ROOT/(name+".json")
        if not path.exists():
            write_json(path,data)
        assert read(path)==data
    print(summary["total"],summary["deliver"],summary["blocked"])
    print({k:s["passed"] for k,s in summary["groups"].items()},summary["errors"])

