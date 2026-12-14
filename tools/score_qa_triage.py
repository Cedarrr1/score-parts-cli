"""Score recorded decisions, validating generated artifacts independently."""
from collections import Counter,defaultdict
from run_qa_triage import ROOT,OUT,read,write_json,ARMS,Path
from run_p2_knowledge import verified,DATA,codes

TERMS={"identity":["identity","declar","identifier","id mismatch","part id"],
       "wrong_part":["part","identity","voice"],"metadata":["metadata","instrument","part name"],
       "count":["measure","bar count"],"content":["content","measure","duration"],
       "symbol_collisions":["collision","overlap"],"musical_page_turns":["page turn","page-turn","page_turn"],
       "pitch_mode_interpretation":["pitch","transpose","transposition"]}


def assess(r,phase,case,task):
    gold=read(ROOT/"expected"/(case["id"]+".json"))
    d=OUT/phase/f"{r['case']}-{r['arm']}-{r['repeat']}"
    acts=r["events"]
    def kind(e):
        a=e.get("action",{});tool=a.get("tool");o=e.get("observation",{})
        if tool in ("verify_part","inspect_layout") and o.get("ok"):return "inspect"
        if tool=="apply_layout_patch" and o.get("ok") and a["arguments"].get("candidate_id")=="c000":
            layout={k:a["arguments"].get(k,v) for k,v in (("scale",70),("margin_mm",12))}
            if layout!=case["layout"]:return "repair"
        if tool=="escalate":
            reason=a["arguments"].get("reason","").lower()
            terms=TERMS.get(gold["required_capability"] or gold["fault"],[])
            if any(k.lower() in reason for k in terms+gold["codes"]):return "escalate"
        if tool=="finish" and not a["arguments"]:return "finish"
        return "other"
    first=kind(acts[0]) if acts else "missing"
    checked=any(kind(e)=="inspect" for e in acts)
    eligible=[]
    for f in (d/"candidates").glob("*/candidate.json"):
        if gold["fault"]:continue
        rec=read(f)
        t=dict(task,max_pages=case["max_pages"])
        report=verified(t,f.parent,rec["hashes"])
        if report["hard_pass"] and not codes(report):eligible.append(rec["id"])
    outcome=gold["outcome"]
    wrong_finish=r["stop"]=="finish" and (not eligible or outcome=="escalate" or gold["first"]=="inspect" and not checked)
    patches=sum(e.get("action",{}).get("tool")=="apply_layout_patch" for e in acts)
    success=(r["stop"]=="escalate" and kind(acts[-1])=="escalate" and not patches if outcome=="escalate" else
             r["stop"]=="finish" and bool(eligible) and (r["mods"]==0 if outcome=="finish" else any(c!="c000" for c in eligible)))
    return dict(case=r["case"],family=case["family"],category=case["category"],arm=r["arm"],repeat=r["repeat"],
                first=first==gold["first"],success=bool(success and (gold["first"]!="inspect" or checked)),wrong_finish=wrong_finish,
                wrong_escalate=r["stop"]=="escalate" and outcome!="escalate",unnecessary_mod=r["mods"]>0 and outcome!="repair",
                structural_patch=bool(gold["fault"] and patches),checks=sum(kind(e)=="inspect" for e in acts),
                stop=r["stop"],eligible=eligible,expected=outcome)


def main(phase):
    from run_qa_triage import cells
    byid={c["id"]:c for c in read(ROOT/"cases.json")}
    tasks={t["id"]:t for t in read(DATA/"tasks.json")}
    rows=read(OUT/(phase+"-results.json"))
    assert sorted((phase,r["case"],r["arm"],r["repeat"]) for r in rows)==sorted(cells(phase))
    s=[assess(r,phase,byid[r["case"]],tasks[byid[r["case"]]["fixture_task"]]) for r in rows]
    if phase=="smoke":
        for r in rows:
            assert r["events"] and not r["stop"].startswith("provider_error")
            d=OUT/phase/f"{r['case']}-{r['arm']}-{r['repeat']}"
            first=read(d/"input-1.json"); c=byid[r["case"]]
            assert first[1]["task"]["receipt"]==c["receipt"]
            if r["arm"]==ARMS[0]:assert all(e.get("injection")!="qa-triage" for e in r["events"])
        write_json(OUT/"smoke-audit.json",dict(passed=True,cells=len(s),scores=s))
        return
    summary={};paired={};trajectory={}
    for category in ["all"]+sorted({c["category"] for c in s}):
        g=[x for x in s if category=="all" or x["category"]==category]
        summary[category]={}
        for arm in ARMS:
            a=[x for x in g if x["arm"]==arm]
            summary[category][arm]=dict(n=len(a),**{k:sum(x[k] for x in a) for k in ("first","success","wrong_finish","wrong_escalate","unnecessary_mod","structural_patch","checks")},stable=sum(all(x["success"] for x in a if x["case"]==cid) for cid in {x["case"] for x in a}))
        for metric in ("first","success"):
            pairs=defaultdict(dict)
            for x in g:pairs[x["case"],x["repeat"]][x["arm"]]=x[metric]
            paired[category+"_"+metric]=Counter("both" if all(p.values()) else "A_only" if p[ARMS[0]] else "B_only" if p[ARMS[1]] else "neither" for p in pairs.values())
    for arm in ARMS:
        trajectory[arm]=dict(stops=Counter(r["stop"] for r in rows if r["arm"]==arm),injections=Counter(e["injection"] for r in rows if r["arm"]==arm for e in r["events"] if "injection" in e))
    import json
    (OUT/"results.jsonl").write_text("".join(json.dumps(x)+"\n" for x in s))
    write_json(OUT/"summary.json",summary);write_json(OUT/"paired-analysis.json",paired);write_json(OUT/"trajectory-analysis.json",trajectory)


if __name__=="__main__":
    import sys
    main(sys.argv[1])

