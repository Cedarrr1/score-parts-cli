"""Run prelabelled QA receipt cells. Hidden labels are read only by the scorer."""
import json
import random
import shutil
import sys
from concurrent.futures import ProcessPoolExecutor
from build_qa_triage_dataset import ROOT, CAPS
from run_p2_knowledge import Path, read, sha, write_json, Workbench, APIController, compact, TOOLS, skill_library
from score_parts.repair import classify_failure

OUT=Path("output/qa-triage-v1")
SYSTEM="Choose one next tool call based on the requested goal and candidate receipt. Finish when the requested automated work is complete, or escalate with a specific reason for human review."
ARMS=("layout_only","layout_plus_qa")


def knowledge(name):
    return skill_library.body(name)+"\n"+skill_library.reference(name)


def route(report,goal,arm):
    missing=[k for k in ("identity","measure_content","pdf_geometry") if report.get("coverage",{}).get(k)!="checked"]
    uncovered=[k for k in CAPS if k.replace("_"," ") in goal and report["coverage"].get(k)!="checked"]
    sig=classify_failure(report)
    if not report.get("hard_pass") or missing or uncovered:
        return ("qa-triage","required evidence or structural failure") if arm==ARMS[1] else (None,None)
    if sig in ("mixed","page_only","geometry_only"):
        return "layout-repair",sig
    return None,None


def cell_run(cell):
    phase,cid,arm,rep=cell
    case=next(c for c in read(ROOT/"cases.json") if c["id"]==cid)
    d=OUT/phase/f"{cid}-{arm}-{rep}"
    if (d/"result.json").exists():
        return read(d/"result.json")
    d.mkdir(parents=True,exist_ok=True)
    src=ROOT/case["source"]
    wb=Workbench(src,case["part_id"],d/"candidates",max_pages=case["max_pages"])
    parent=wb.directory/"c000"
    shutil.copytree(ROOT/"candidates"/cid,parent)
    report=case["receipt"]
    hashes={"xml":case["xml_sha256"],"pdf":case["pdf_sha256"]}
    record=dict(id="c000",parent=None,xml=str(parent/"part.musicxml"),pdf=str(parent/"part.pdf"),layout=case["layout"],verification=report,hashes=hashes,provenance=wb.provenance())
    wb.candidates["c000"]=record
    wb.attempts.add((hashes["xml"],case["layout"]["scale"],case["layout"]["margin_mm"]))
    wb._persist(record)
    history=[{"system":SYSTEM},{"task":{"goal":case["goal"],"part_id":case["part_id"],"candidate_id":"c000","max_pages":case["max_pages"],"layout":case["layout"],"receipt":report}}]
    adapter=APIController()
    assert adapter.model=="deepseek-flash" and adapter.reasoning_effort=="none" and adapter.configuration["base_url"].rstrip("/")=="https://api.deepseek.com"
    events=[];loaded=[];seen=set();tokens=mods=0;stop="decision_limit"
    for step in range(1,6):
        skill,reason=route(report,case["goal"],arm)
        event={"step":step,"coverage_before":report.get("coverage"),"findings_before":report.get("findings")}
        if skill and skill not in loaded:
            loaded.append(skill)
            history[0]["system"]+="\n"+knowledge(skill)
            event.update(injection=skill,injection_reason=reason)
        write_json(d/f"input-{step}.json",history)
        if tokens+len(json.dumps(history+TOOLS,ensure_ascii=False).encode())+512>64000:
            stop="token_limit";break
        try:
            action=adapter.next_action(history,TOOLS,512)
        except Exception as exc:
            stop="provider_error_"+type(exc).__name__;break
        event.update(action=action,usage=adapter.last_usage)
        events.append(event)
        tokens+=sum(adapter.last_usage[k] for k in ("tokens_in","tokens_out"))
        tool,args=action["tool"],action["arguments"]
        if tokens>64000:
            stop="token_limit";break
        if tool in ("finish","escalate"):
            stop=tool;break
        key=(json.dumps(action,sort_keys=True),len(wb.candidates),json.dumps(report,sort_keys=True))
        if key in seen:
            stop="repeated_action";break
        seen.add(key)
        real=tool=="apply_layout_patch" and not args.get("dry_run")
        if real and mods>=3:
            stop="modification_limit";break
        result=wb.call(tool,args)
        obs=compact(result)
        event["observation"]=obs
        if result["ok"] and result["artifacts"]:
            child=result["artifacts"][0]
            report=compact(child["verification"])
            if real: mods+=1
        event.update(coverage_after=report.get("coverage"),findings_after=report.get("findings"))
        history.append({"action":action,"observation":obs})
    row=dict(case=cid,family=case["family"],category=case["category"],arm=arm,repeat=rep,stop=stop,tokens=tokens,mods=mods,events=events)
    write_json(d/"result.json",row)
    return row


def cells(phase):
    rows=read(ROOT/"cases.json")
    if phase=="smoke":
        rows=[rows[i] for i in (0,9,2,19,12,21,6,31)]
    out=[(phase,c["id"],a,r) for c in rows for a in ARMS for r in range(1 if phase=="smoke" else 3)]
    random.Random(20261211).shuffle(out)
    return out


if __name__=="__main__":
    phase=sys.argv[1]
    assert phase in ("smoke","full")
    if phase=="full":
        assert read(OUT/"smoke-audit.json")["passed"]
    with ProcessPoolExecutor(max_workers=6) as pool:
        rows=list(pool.map(cell_run,cells(phase)))
    write_json(OUT/(phase+"-results.json"),rows)

