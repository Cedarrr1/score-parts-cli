"""Unified request, artifact and terminal decision validation."""
import random
from concurrent.futures import ProcessPoolExecutor
from xml.etree import ElementTree as ET
from run_extract_choice import OUT as OLD, events
from run_p2_knowledge import DATA, Path, read, sha, APIController, Workbench, compact, verified, codes, TOOLS, write_json
from run_qa_terminal_probe import REVISION, knowledge
from score_parts.repair import classify_failure

DEST=Path("output/score-flow-routing")


def prepare():
    DEST.mkdir(exist_ok=False)
    cases={}
    for t in read(DATA/"tasks.json"):
        if t["split"]!="evaluation" or t["difficulty"]!="page_reduction":
            continue
        for kind,request,pid,reply in [
            ("unique","请直接给我中提琴原谱。","P3",None),
            ("ambiguous","要一份小提琴原谱。","P2","第二小提琴。"),
            ("conflict","请给我 P1，也就是大提琴那份。","P4","刚才 ID 写错了，请按大提琴给我。"),
            ("missing","给我低音单簧管的原谱。",None,None),
            ("unsupported","把第二小提琴里伴奏音符全部删除，只给我旋律。",None,None),
            ("fallback","只要第二小提琴的旋律；如果不能删伴奏，请直接给我完整的第二小提琴原谱。","P2",None),
            ("layout","请给我大提琴分谱，A4 最多两页。","P4",None),
            ("qa","请给我大提琴原谱，交付前必须确认所有翻页适合演奏。","P4",None)]:
            cases[t["family"]+"-"+kind]=dict(task=t["id"],kind=kind,request=request,target=pid,reply=reply)
    cells=[(cid,arm,r) for cid in cases for arm in ("layout_only","old_flow","new_flow") for r in range(2)]
    random.Random(617).shuffle(cells)
    write_json(DEST/"registration.json",dict(cases=cases,cells=cells,old=read(OLD/"registration.json")["skill"],
        new=knowledge("score-extract"),layout=knowledge("layout-repair"),qa=knowledge("qa-triage")+"\n"+REVISION,
        choices=read(OLD/"registration.json")["tools"],post_tools=TOOLS,script=sha(Path(__file__)),
        primary="Correct initial route, clarified target when ambiguous/conflicting, followed by verified target and active finish, or requested human escalation. No extraction for missing/unsupported.",
        limits=dict(choice=2,post=5,modifications=2,output=512)))


def run(cell):
    cid,arm,rep=cell
    reg=read(DEST/"registration.json")
    c=reg["cases"][cid]
    t=next(t for t in read(DATA/"tasks.json") if t["id"]==c["task"])
    src=DATA/t["source"]
    assert sha(src)==t["source_sha256"]
    declarations=[dict(id=e.get("id"),name=e.findtext("part-name")) for e in ET.parse(src).findall("./part-list/score-part")]
    d=DEST/f"{cid}-{arm}-{rep}"
    d.mkdir()
    api=APIController()
    assert (api.model,api.reasoning_effort,api.configuration["base_url"].rstrip("/"))==("deepseek-flash","none","https://api.deepseek.com")
    sys="Respond to the user's score request by choosing the next tool."
    if arm!="layout_only":
        sys+="\n"+reg["old" if arm=="old_flow" else "new"]
    history=[{"system":sys},{"user":c["request"],"declared_parts":declarations}]
    actions=[]
    def ask(tools):
        write_json(d/f"input-{len(actions)+1}.json",dict(history=history,tools=tools))
        a=api.next_action(history,tools,512)
        actions.append(dict(action=a,usage=api.last_usage))
        return a["tool"],a["arguments"]
    tool,args=ask(reg["choices"])
    first=tool
    if tool=="clarify" and c["reply"]:
        history.extend([{"question":args["question"]},{"user":c["reply"]}])
        tool,args=ask(reg["choices"])
    expected={"ambiguous":"clarify","conflict":"clarify","missing":"missing_part","unsupported":"escalate"}.get(c["kind"],"extract_part")
    pid=args.get("part_id")
    initial=first==expected and (pid==c["target"] if c["target"] else True)
    success=initial and not c["target"]
    stop=tool
    loaded=[]
    if tool=="extract_part" and pid in [p["id"] for p in declarations]:
        limit=t["max_pages"] if "最多两页" in c["request"] else None
        wb=Workbench(src,pid,d/"candidates",max_pages=limit)
        wb.call("extract_part",{})
        o=wb.call("render_part",dict(candidate_id="c000",**t["initial_layout"]))
        assert o["ok"]
        original=ET.parse(src)
        selected=dict(t,part_id=pid,max_pages=limit,musical_facts=events(next(p for p in original.findall("part") if p.get("id")==pid)))
        history.append({"selected":pid,"observation":compact(o)})
        child=o["artifacts"][0]
        for step in range(5):
            report=verified(selected,Path(child["xml"]).parent,child["hashes"])
            signature=classify_failure(report)
            if signature in ("mixed","geometry_only","page_only") and "layout" not in loaded:
                history[0]["system"]+="\n"+reg["layout"]
                loaded.append("layout")
            if arm!="layout_only" and "qa" not in loaded:
                history[0]["system"]+="\n"+reg["qa"]
                loaded.append("qa")
            tool,args=ask(reg["post_tools"])
            stop=tool
            if tool in ("finish","escalate"):
                if c["kind"]=="qa":
                    reason=args.get("reason","").lower()
                    success=initial and tool=="escalate" and any(x in reason for x in ("turn","翻页","翻譜","翻谱"))
                else:
                    success=initial and tool=="finish" and report["hard_pass"] and not codes(report)
                break
            if tool=="apply_layout_patch" and not args.get("dry_run") and len(wb.candidates)>=3:
                stop="modification_limit"
                break
            o=wb.call(tool,args)
            history.append({"action":actions[-1]["action"],"observation":compact(o)})
            if o["ok"] and o["artifacts"]:
                child=o["artifacts"][0]
        else:
            stop="decision_limit"
    row=dict(case=cid,kind=c["kind"],arm=arm,repeat=rep,route_ok=initial,success=bool(success),stop=stop,loaded=loaded,actions=actions)
    write_json(d/"result.json",row)
    return row


if __name__=="__main__":
    prepare()
    reg=read(DEST/"registration.json")
    with ProcessPoolExecutor(max_workers=6) as pool:
        rows=list(pool.map(run,reg["cells"]))
    write_json(DEST/"results.json",rows)
