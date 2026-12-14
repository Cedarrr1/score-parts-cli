"""G7f paired schema test. Identical observations share one response for raw/adapter."""
from concurrent.futures import ThreadPoolExecutor
from random import Random
from dataclasses import asdict, replace
from g7f_pool import OUT,read
from g7e import (sha, MODEL, ask, client, save, Preferences, record, references,
                 checked_reference, model_context, prompt, local_request, validate)
from score_parts.layout_router import decision_schema, decode_action

SYSTEM="Call layout_decision exactly once. "+'Return the requested action inside decision.'


def design(e):
    d=OUT/e["id"]
    assert sha(d/"source.musicxml")==e["sha"]
    rows=read(d/"audit.json")["rows"]
    for r in rows:
        assert sha(d/r["part"]["file"])==r["part"]["layout_metrics"]["pdf_sha256"]
    i=int(d.name[1:])
    lo=min(rows,key=lambda r:(r["pages"],r["staff_mm"]))
    hi=max(rows,key=lambda r:r["staff_mm"])
    a,b=[("岚桥","水杉"),("南亭","北辰"),("铜铃","青瓦"),("竹林","新月"),("赤岩","云帆")][i%5]
    versions=[(a,lo),(b,hi),("备用稿",rows[1])]
    Random(708+i).shuffle(versions)
    score={}
    ids={}
    old=rows[-1]["part"]
    for name,r in versions:
        pref=dict(pages=r["pages"],staff=int(r["staff_mm"]*100)/100)
        part=dict(r["part"],layout_preferences=pref,preference_history=[dict(request="保存为"+name+"版",preferences=pref)])
        record(score,d,old,part)
        ids[name]=score["task_graphs"][e["pid"]]["head"]
        old=part
    refs=list(references(score,e["pid"]))
    for ref in refs:
        checked_reference(d,score,e["pid"],ref["event"])
    first,second=ids[a],ids[b]
    cap=lo["pages"]
    limit=max(cap+1,hi["pages"])
    minimum=int(hi["staff_mm"]*100)/100
    turns=[]
    g=Preferences()
    def add(q,route,binding=None,**delta):
        nonlocal g
        g=replace(g,**delta)
        turns.append(dict(q=q,route=route,binding=binding or {},goal=asdict(g)))
    query=[f"谱表最小值以{b}为准，页数别超过{a}的要求",f"页数封顶照{a}版办，五线谱的高度下限照{b}版办",
           f"{a}版只借页数限制，{b}版只借谱表限制",f"要{b}版的谱表下限，另把页数上限换成{a}版的",
           f"请拼一下这两项：页数上限来自{a}，谱表最低高度来自{b}"][i%5]
    add(query,"bindings",dict(pages=first,staff=second),pages=cap,staff=minimum)
    add(f"{cap}页无法满足，才可以接受{limit}页","local",fallback_pages=limit)
    add(["先把用纸张数压到最低","优先减少纸张用量"][i%2],"priority",priority="省纸")
    add(["取消加页许可","撤销备用页数"][i%2],"local",fallback_pages=0)
    add(f"谱表不少于{int(lo['staff_mm']*100)/100}毫米","local",staff=int(lo["staff_mm"]*100)/100)
    add([f"单独套用{b}的谱表高度下限",f"五线谱的高度下限回到{b}当时的要求"][i%2],
        "bindings",dict(staff=second),staff=minimum)
    add(["接下来以谱表尽可能大为首要目标","现在先追求更大的五线谱"][i%2],"priority",priority="大谱表")
    add(f"只有{cap}页不行才放宽到{limit}页","local",fallback_pages=limit)
    return dict(id=e["id"],refs=refs,turns=turns)


def request(api,path,ctx,tools):
    style=prompt(ctx["route"])
    if path.exists():
        result=read(path)
        assert result["observation"]==ctx
        return result
    if not tools:
        result=ask(api,style,ctx)
    else:
        import json
        fn=dict(name="layout_decision",description="Submit one decision",parameters=decision_schema(ctx))
        res=api.chat.completions.create(model=MODEL,temperature=0,max_tokens=256,
            extra_body={"thinking":{"type":"disabled"}},tools=[dict(type="function",function=fn)],
            tool_choice=dict(type="function",function=dict(name=fn["name"])),
            messages=[dict(role="system",content=SYSTEM+" "+style),
                      dict(role="user",content=json.dumps(ctx,ensure_ascii=False))])
        msg=res.choices[0].message
        calls=msg.tool_calls or []
        raw=calls[0].function.arguments if len(calls)==1 and calls[0].function.name==fn["name"] else ""
        result=dict(model=res.model,raw=raw,message=msg.model_dump(),observation=ctx,usage=res.usage.model_dump())
    save(path,result)
    return result


def action_of(resp,tools):
    a=decode_action(resp["raw"])
    if tools:
        if not isinstance(a,dict) or set(a)!={"decision"}:
            raise ValueError("envelope")
        a=a["decision"]
    return a


def frozen():
    path=OUT/"plan.json"
    if not path.exists():
        cases=list(map(design,read(OUT/"works.json")))
        save(path,dict(model=MODEL,cases=cases,system=SYSTEM,prompts={k:prompt(k) for k in ("priority","bindings")},
            arms=["legacy","normalized","tool"],criteria="exact sources, state and top verified PDF or empty; no semantic retry"))
    return read(path)


if __name__=="__main__":
    plan=frozen()
    api=client()
    jobs=[]
    for c in plan["cases"]:
        for i,t in enumerate(c["turns"]):
            q=t["q"]
            if local_request(q):
                continue
            ctx=model_context(q,c["refs"])
            for tools in (True,False):
                jobs.append((api,OUT/f"{c['id']}-{i}-{int(tools)}.json",ctx,tools))
    Random(733).shuffle(jobs)
    request(*next(j for j in jobs if j[-1]))
    with ThreadPoolExecutor(8) as p:
        list(p.map(lambda j:request(*j),jobs))
    print(len(jobs))

