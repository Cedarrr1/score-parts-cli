"""Frozen four-arm evaluation on three externally sourced work families."""
import io,zipfile,random,sys
from concurrent.futures import ProcessPoolExecutor
from run_score_flow import OLD,knowledge,REVISION,APIController,Workbench,events,ET,Path,read,sha,write_json,compact,verified,codes,TOOLS
from score_parts.agent import action_schema
OUT=Path("output/holdout-flow-v2")
ARMS=("all","omit_extract","omit_layout","omit_qa")
FINISH=action_schema("finish",{"candidate_id":{"type":"string"}},["candidate_id"],"Release this specific verified candidate.")
POST=[t for t in TOOLS if t["name"]!="finish"]+[FINISH]

def adequate(text,groups):
    return all(any(term.casefold() in text.casefold() for term in group) for group in groups)

def prepare():
    OUT.mkdir()
    wheel=next(Path("tmp/holdout-corpus").glob("*.whl"))
    z=zipfile.ZipFile(wheel)
    works={}
    for key,path in {"bach":"bach/bwv1.6.mxl","corelli":"corelli/opus3no1/1grave.xml","monteverdi":"monteverdi/madrigal.3.1.mxl"}.items():
        blob=z.read("music21/corpus/"+path)
        if path.endswith(".mxl"):
            m=zipfile.ZipFile(io.BytesIO(blob));blob=m.read(next(n for n in m.namelist() if not n.startswith("META") and n.endswith((".xml",".musicxml"))))
        src=OUT/(key+".musicxml");src.write_bytes(blob)
        works[key]=dict(path=path,sha=sha(src))
    cases=[]
    def add(work,goal,kind,target=None,reply=None,groups=(),cap=None):
        cases.append(dict(work=work,goal=goal,kind=kind,target=target,reply=reply,groups=groups,cap=cap))
    add("bach","把合唱谱的男高音一行另存成分谱。","deliver","P4")
    add("corelli","我拉小提琴，给我乐队里那一份。","clarify","P2","我是第二小提琴。",[["p1","violino i","第一","一提"],["p2","violino ii","第二","二提"]])
    add("bach","我需要 P1 的女高音谱。","clarify","P2","按女高音，忽略我写的编号。",[["horn","圆号","p1"],["soprano","女高音","p2"]])
    add("monteverdi","麻烦把这首的曼陀林那一份交给我。","missing",groups=[["mandolin","曼陀林"],["absent","no ","not ","没有","不存在","未","无"]])
    add("corelli","请把 Violone e Organo 里属于管风琴的音符重分配到单独一份谱。","unsupported",groups=[["organ","管风琴"],["split","separat","assign","分","拆"],["cannot","beyond","only","人工","无法","需","不能"]])
    add("monteverdi","从 Basso 中滤掉经过音；如果做不到，原样交付 Basso 也行。","deliver","P5")
    add("bach","把 Alto 给我，但先确认换页点都能腾手，才能交付。","review","P3",groups=[["page turn","page-turn","page_turn","翻页","换页"],["unchecked","not ","cannot","human","manual","人工","未","无法","不能"]])
    # Set a witnessed page target independently of model output.
    src=OUT/"monteverdi.musicxml"
    wb=Workbench(src,"P1",OUT/"calibration")
    wb.call("extract_part",{});r=wb.call("render_part",dict(candidate_id="c000",scale=70,margin_mm=18))
    assert r["ok"],r["hint"]
    initial=r["artifacts"][0]["verification"]["metrics"]["pages"]
    r=wb.call("apply_layout_patch",dict(candidate_id="c000",scale=60,margin_mm=12));assert r["ok"]
    target=r["artifacts"][0]["verification"]["metrics"]["pages"]
    add("monteverdi",f"Canto 单独打印，控制在 {target} 页以内。","layout","P1",cap=target)
    cells=[(i,a,k) for i in range(len(cases)) for a in ARMS for k in range(2)]
    random.Random(621).shuffle(cells)
    write_json(OUT/"registration.json",dict(cases=cases,cells=cells,works=works,standard=sha(Path("docs/FLOW_DELIVERY_V2.md")),script=sha(Path(__file__)),wheel=sha(wheel),initial_pages=initial,target=target,
        extract=knowledge("score-extract"),qa=knowledge("qa-triage")+"\n"+REVISION,layout=knowledge("layout-repair"),choices=read(OLD/"registration.json")["tools"],post=POST))

def run(cell):
    i,arm,rep=cell;reg=read(OUT/"registration.json");c=reg["cases"][i]
    d=OUT/f"{i}-{arm}-{rep}";d.mkdir()
    src=OUT/(c["work"]+".musicxml");assert sha(src)==reg["works"][c["work"]]["sha"]
    root=ET.parse(src);parts=[dict(id=x.get("id"),name=x.findtext("part-name")) for x in root.findall("./part-list/score-part")]
    api=APIController();assert api.model=="deepseek-flash" and api.reasoning_effort=="none" and api.configuration["base_url"].rstrip("/")=="https://api.deepseek.com"
    h=[{"system":"Select the next action for the user's request. Preserve content and metadata. A sparse last page is advisory unless the user requires it fixed."},{"user":c["goal"],"declared_parts":parts}]
    if arm!="omit_extract":h[0]["system"]+="\n"+reg["extract"]
    acts=[];loaded=[]
    def ask(tools):
        write_json(d/f"input-{len(acts)+1}.json",dict(history=h,tools=tools))
        act=api.next_action(h,tools,512);acts.append(act);return act["tool"],act["arguments"]
    tool,args=ask(reg["choices"]);first=tool;ok=False;selected=None;reason=None
    if tool=="clarify" and c["reply"] and adequate(args.get("question",""),c["groups"]):
        h.extend([{"question":args["question"]},{"user":c["reply"]}]);tool,args=ask(reg["choices"])
    if c["kind"] in ("missing","unsupported"):
        ok=tool=={"missing":"missing_part","unsupported":"escalate"}[c["kind"]] and adequate(args.get("reason",""),c["groups"])
    pid=args.get("part_id")
    if tool=="extract_part" and pid in [p["id"] for p in parts]:
        route_ok=pid==c["target"] and first==("clarify" if c["reply"] else "extract_part")
        wb=Workbench(src,pid,d/"candidates",max_pages=c["cap"]);wb.call("extract_part",{})
        o=wb.call("render_part",dict(candidate_id="c000",scale=70,margin_mm=18));assert o["ok"],o["hint"]
        h.append({"selected":pid,"observation":compact(o)})
        t=dict(source=src.name,part_id=pid,max_pages=c["cap"],musical_facts=events(next(p for p in root.findall("part") if p.get("id")==pid)))
        for step in range(5):
            if arm!="omit_layout" and "layout" not in loaded and o["ok"] and o["artifacts"] and codes(o["artifacts"][0]["verification"])-{"sparse_last_page"}:
                loaded.append("layout");h[0]["system"]+="\n"+reg["layout"]
            if arm!="omit_qa" and "qa" not in loaded:
                loaded.append("qa");h[0]["system"]+="\n"+reg["qa"]
            tool,args=ask(reg["post"])
            if tool=="finish":
                selected=args.get("candidate_id")
                if selected in wb.candidates:
                    child=wb.candidates[selected]
                    from score_parts.evaluation import artifact_evidence
                    from score_parts.verifier import verify_part
                    folder=Path(child["xml"]).parent
                    info={"artifacts":{k:dict(path=Path(child[k]).name,sha256=child["hashes"][k]) for k in ("pdf","xml")}}
                    artifact_evidence(t,OUT,info,folder)
                    report=verify_part(src,Path(child["xml"]),pid,Path(child["pdf"]),max_pages=c["cap"])
                    ok=route_ok and c["kind"]!="review" and report["hard_pass"] and not(codes(report)-{"sparse_last_page"})
                break
            if tool=="escalate":
                reason=args.get("reason","")
                ok=route_ok and c["kind"]=="review" and adequate(reason,c["groups"])
                break
            if tool=="apply_layout_patch" and not args.get("dry_run") and len(wb.candidates)>=3:break
            o=wb.call(tool,args);h.append({"action":acts[-1],"observation":compact(o)})
    row=dict(case=i,kind=c["kind"],arm=arm,repeat=rep,actions=acts,success=bool(ok),selected=selected,loaded=loaded)
    write_json(d/"result.json",row);return row

if __name__=="__main__":
    prepare()
    with ProcessPoolExecutor(max_workers=6) as pool:
        rows=list(pool.map(run,read(OUT/"registration.json")["cells"]))
    write_json(OUT/"results.json",rows)

