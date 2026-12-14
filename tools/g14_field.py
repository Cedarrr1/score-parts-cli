"""G14 gated, single-attempt field classification. Frozen inputs only."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from random import Random
import sys

from g14_baseline import load, run, report, read, sha, ROOT, write_json
from score_parts.flash_layout import client, ask, MODEL
from score_parts.layout_router import prompt, decode_action, decision_schema

TOOL = "--schema" in sys.argv
OUT = ROOT/("field-schema" if TOOL else "field")
SYSTEM = prompt("relation")


def schema_request(api, context):
    fn = dict(name="layout_decision",description="Submit one decision",parameters=decision_schema(context))
    response = api.chat.completions.create(
        model=MODEL,temperature=0,max_tokens=256,extra_body={"thinking":{"type":"disabled"}},
        tools=[dict(type="function",function=fn)], tool_choice=dict(type="function",function=dict(name=fn["name"])),
        messages=[dict(role="system",content=SYSTEM+" Wrap this object under decision."),
                  dict(role="user",content=json.dumps(context,ensure_ascii=False))])
    calls = response.choices[0].message.tool_calls or []
    raw = calls[0].function.arguments if len(calls)==1 and calls[0].function.name==fn["name"] else ""
    try:
        envelope = decode_action(raw)
        decision = envelope["decision"] if isinstance(envelope,dict) and set(envelope)=={"decision"} else {}
    except (ValueError,TypeError):
        decision = {}
    return dict(model=response.model,observation=context,tool_raw=raw,action=decision,
                raw=json.dumps(decision,ensure_ascii=False),usage=response.usage.model_dump())


def key(context):
    return sha256(json.dumps([MODEL,SYSTEM,context],sort_keys=True).encode()).hexdigest()


def main():
    cases = load()
    baseline = read(ROOT/"baseline.json")
    assert report(baseline)==read(ROOT/"baseline-summary.json")
    assert not any(t["unsafe"] for t in baseline)
    assert any(t["positive"] and not t["passed"] and t["context"] for t in baseline)
    assert not any(t["positive"] and not t["passed"] and t["path"] for t in baseline)
    inputs = {key(t["context"]):t["context"] for t in baseline if t["context"]}
    OUT.mkdir(exist_ok=True)
    plan = dict(model=MODEL,system=SYSTEM,inputs=inputs,source=sha(ROOT/"plan.json"),
                baseline=sha(ROOT/"baseline.json"),temperature=0,attempts=1)
    if TOOL:
        assert plan==read(ROOT/"field"/"calls.json")
        plan.update(diagnostic="post-hoc function schema with decision envelope",
                    schema=decision_schema(next(iter(inputs.values()))))
    if not (OUT/"calls.json").exists():
        write_json(OUT/"calls.json",plan)
    assert plan==read(OUT/"calls.json")
    keys=list(inputs)
    Random(14).shuffle(keys)
    missing=[k for k in keys if not (OUT/(k+".json")).exists()]
    print("unique",len(keys),"uncached",len(missing),flush=True)
    if missing:
        if "--run" not in sys.argv:
            return
        api=client().with_options(max_retries=0)
        def fetch(k):
            try:
                r=schema_request(api,inputs[k]) if TOOL else ask(api,SYSTEM,inputs[k])
            except Exception as exc:
                r=dict(observation=inputs[k],error=type(exc).__name__,raw="",usage={})
            write_json(OUT/(k+".json"),r)
            return not r.get("error")
        if not fetch(missing[0]):
            raise SystemExit("First request failed, stop.")
        with ThreadPoolExecutor(5) as pool:
            list(pool.map(fetch,missing[1:]))
    replies={k:read(OUT/(k+".json")) for k in keys}
    def action(context):
        r=replies[key(context)]
        assert r["observation"]==context
        return decode_action(r["raw"])
    traces = run(cases,action)
    counts=Counter()
    for b,t in zip(baseline,traces,strict=True):
        assert (b["kind"],b["work"],b["context"])==(t["kind"],t["work"],t["context"])
        if not t["context"]:
            assert t==b
        else:
            r=replies[key(t["context"])]
            t.update(action=r.get("action"),usage=r["usage"])
        counts[("both_fail","C_only","B_only","both_pass")[2*int(b["passed"])+int(t["passed"])]]+=1
    summary=report(traces)
    summary.update(pairs=dict(counts),unique=len(keys),
                   failures=sum("error" in r for r in replies.values()),
                   usage={k:sum(r["usage"].get(k,0) for r in replies.values())
                          for k in ("prompt_tokens","completion_tokens","total_tokens")},
                   models=dict(Counter(r.get("model","error") for r in replies.values())))
    for name,data in (("traces",traces),("summary",summary)):
        f=OUT/(name+".json")
        if not f.exists():
            write_json(f,data)
        assert read(f)==data
    print({k:v for k,v in summary.items() if k not in ("groups","errors")})
    print({k:v for k,v in summary["groups"].items() if v["context"]})
    if summary["total"]["unsafe"]:
        print("Stop expansion. Inspect wrong edits and writes.")


if __name__=="__main__":
    main()

