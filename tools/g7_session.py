"""Continuous controller replay using real, accepted G5 artifacts."""
from dataclasses import asdict
from g5_eval import ROOT, read, save, Preferences, resolve, checked_reference, record, references
from score_parts.layout_task import bind


def session(c):
    e=c["work"]
    d=ROOT/e["id"]
    rows=sorted(read(d/"audit.json")["rows"],key=lambda r:r["pages"])
    score={}
    current=rows[1]["part"]
    trace=[]
    def adopt(part,text,pref,undo=False,events=()):
        nonlocal current
        state=asdict(pref)
        new=dict(part,layout_preferences=state,preference_history=[dict(request=text,preferences=state,sources=events)])
        record(score,d,current,new,undo=undo)
        current=new
        ref=next(references(score,e["pid"]))
        checked_reference(d,score,e["pid"],ref["event"])
        trace.append(dict(text=text,event=ref["event"],sha=ref["candidate"]["sha"],state=state))
        return ref
    def parse(text):
        return bind(text,list(references(score,e["pid"])))
    cap=rows[-1]["pages"]
    a=adopt(rows[-1]["part"],"保存为青松版",Preferences(pages=cap,fallback_pages=cap+1))
    floor=int(rows[0]["staff_mm"]*100)/100
    b=adopt(rows[0]["part"],"保存为白露版",Preferences(staff=floor))
    q="组合青松版的页数上限和白露版的谱表下限，省纸优先"
    t=parse(q)
    assert t.preferences.pages==cap and t.preferences.staff==floor and not t.preferences.fallback_pages
    choices,_=resolve(rows,t.preferences,complete=True)
    assert choices[0]["pages"]<=cap and choices[0]["staff_mm"]>=floor
    mix=adopt(choices[0]["part"],q,t.preferences,events=t.events)
    q="回到青松版"
    t=parse(q)
    assert not t.preferences.fallback_pages
    ref=checked_reference(d,score,e["pid"],t.events[0])
    restored=adopt(ref["candidate"]["snapshot"],q,t.preferences,events=t.events)
    assert restored["candidate"]["sha"]==a["candidate"]["sha"]
    undo=adopt(mix["candidate"]["snapshot"],"撤销",Preferences(**mix["preferences"]),True)
    assert undo["candidate"]["sha"]==mix["candidate"]["sha"]
    adopt(current,"保存为青松版",Preferences(**undo["preferences"]))
    try:
        parse("恢复青松版")
    except ValueError:
        trace.append(dict(text="恢复青松版",action="clarify"))
    else:
        raise AssertionError("ambiguous")
    q="恢复#"+b["event"]
    t=parse(q)
    ref=checked_reference(d,score,e["pid"],t.events[0])
    final=adopt(ref["candidate"]["snapshot"],q,t.preferences,events=t.events)
    assert final["candidate"]["sha"]==b["candidate"]["sha"]
    return trace


if __name__=="__main__":
    traces={c["work"]["id"]:session(c) for c in read(ROOT/"plan.json")["cases"]}
    save(ROOT.parent/"g7.json",traces)
    print(len(traces),sum(map(len,traces.values())))

