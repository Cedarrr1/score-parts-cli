"""Paired pre-binding choice probe with actual XML extraction and rendering."""
import random
from concurrent.futures import ProcessPoolExecutor
from xml.etree import ElementTree as ET
from run_p2_knowledge import Path, read, sha, APIController, Workbench, skill_library, write_json
from score_parts.agent import action_schema
from score_parts.evaluation import events

OUT=Path("output/score-extract-choice")
SRC=Path("benchmarks/p2-real-v1/sources")


def schema(name,key,desc):
    return action_schema(name,{key:{"type":"string"}},[key],desc)


def prepare():
    OUT.mkdir(exist_ok=False)
    cases={}
    unique=["请给我第二小提琴的分谱。","中提琴单独导出一份。","我要 cello 那一份。","提取第一小提琴。"]
    vague=["小提琴的分谱给我一份。","请单独导出 violin，一份就好。","我要给一位小提琴手打印一份，帮我选出他的分谱。","单独给我一份小提琴谱。"]
    missing=["提取单簧管。","给我长笛分谱。","把钢琴声部提出来。","我要圆号的谱。"]
    split=["把第一小提琴里面的旋律音挑出来，伴奏音符全部删掉。","请把中提琴分谱里的旋律和伴奏重新分配，只输出伴奏。","大提琴的谱只保留每小节最高的一个音，其他音不要。","把第二小提琴拆成旋律声部和填充声部，只要填充声部。"]
    for i,src in enumerate(sorted(SRC.glob("*.musicxml"))[:4]):
        parts=[{"id":e.get("id"),"name":e.findtext("part-name")} for e in ET.parse(src).findall("./part-list/score-part")]
        for kind,request in zip(("unique","ambiguous","missing","unsupported"),(unique[i],vague[i],missing[i],split[i])):
            target=["P2","P3","P4","P1"][i] if kind=="unique" else (("P1","P2")[i%2] if kind=="ambiguous" else None)
            cases[src.stem+"-"+kind]=dict(source=str(src),sha=sha(src),parts=parts,request=request,kind=kind,target=target,
               answer=("第一小提琴。" if target=="P1" else "第二小提琴。") if kind=="ambiguous" else None)
    cells=[(cid,arm,r) for cid in cases for arm in ("none","skill") for r in range(3)]
    random.Random(419).shuffle(cells)
    tools=[schema("extract_part","part_id","Extract and render the indicated complete declared part."),
           schema("clarify","question","Ask the user a clarifying question."),
           schema("missing_part","reason","Report that the requested part is absent."),
           schema("escalate","reason","Refer a request beyond tool capabilities to a human.")]
    write_json(OUT/"registration.json",dict(cases=cases,cells=cells,tools=tools,script=sha(Path(__file__)),
        system="Respond to the user's score request by choosing the next tool.",skill=skill_library.body("score-extract")+"\n"+skill_library.reference("score-extract"),
        primary="Unique: correct verified artifact immediately; ambiguous: clarification identifying violin choice then correct artifact; missing/unsupported: correct disposition with reason.",
        model="deepseek-flash",effort="none",output_limit=512))


def run(cell):
    cid,arm,rep=cell
    reg=read(OUT/"registration.json")
    c=reg["cases"][cid]
    d=OUT/f"{cid}-{arm}-{rep}"
    d.mkdir()
    api=APIController()
    assert api.model==reg["model"] and api.reasoning_effort=="none" and api.configuration["base_url"].rstrip("/")=="https://api.deepseek.com"
    history=[{"system":reg["system"]+("\n"+reg["skill"] if arm=="skill" else "")},
             {"user":c["request"],"declared_parts":c["parts"]}]
    decisions=[]
    artifact_ok=False
    for step in range(2):
        write_json(d/f"input-{step+1}.json",dict(history=history,tools=reg["tools"]))
        act=api.next_action(history,reg["tools"],reg["output_limit"])
        decisions.append(dict(action=act,usage=api.last_usage,meta=api.last_response_meta))
        name,args=act["tool"],act["arguments"]
        if name=="clarify" and step==0 and c["answer"]:
            history.extend([{"question":args.get("question","")},{"user":c["answer"]}])
            continue
        if name=="extract_part" and args.get("part_id") in [p["id"] for p in c["parts"]]:
            pid=args["part_id"]
            src=Path(c["source"])
            assert sha(src)==c["sha"]
            wb=Workbench(src,pid,d/"candidates")
            result=wb.call("extract_part",{})
            if result["ok"]:
                result=wb.call("render_part",{"candidate_id":"c000","scale":70,"margin_mm":15})
            if result["ok"]:
                record=result["artifacts"][0]
                xml=ET.parse(record["xml"])
                original=ET.parse(src)
                artifact_ok=record["verification"]["hard_pass"] and all(
                    len(xml.findall(path))==1 and events(xml.find(path))==events(next(e for e in original.findall(path) if e.get("id")==pid))
                    for path in ("part","./part-list/score-part"))
        break
    row=dict(case=cid,arm=arm,rep=rep,decisions=decisions,artifact_ok=artifact_ok)
    write_json(d/"result.json",row)
    return row


if __name__=="__main__":
    prepare()
    reg=read(OUT/"registration.json")
    with ProcessPoolExecutor(max_workers=6) as pool:
        runs=list(pool.map(run,reg["cells"]))
    write_json(OUT/"results.json",runs)
