"""Exercise product record, re-open, dependency and restore on verified real files."""
from copy import deepcopy
from g7f_pool import OUT,read
from g5_eval import save
from score_parts.task_memory import record, references, lineage, verify_dependencies
from score_parts.layout_task import bind


def run(work):
    d=OUT/work["id"]
    rows=read(d/"audit.json")["rows"]
    score={}
    events=[]
    previous=rows[-1]["part"]
    for i in range(4):
        item=rows[i%len(rows)]
        pref=dict(staff=4.0,pages=max(r["pages"] for r in rows))
        assert item["staff_mm"]>=4
        new=dict(item["part"],layout_preferences=pref)
        origins={"staff":events[1]} if i==3 else {"staff":events[0]} if i==1 else {}
        record(score,d,previous,new,parent_event=events[0] if i==3 else None,origins=origins)
        previous=new
        events.append(score["task_graphs"][work["pid"]]["head"])
    path=OUT.parent/"g8"/"lineage"/(work["id"]+".json")
    save(path,score)
    graph=read(path)
    index={r["event"]:r for r in references(graph,work["pid"])}
    a,b,c,last=events
    assert list(index)==events[::-1]
    assert lineage(index,last)==[last,a]
    assert lineage(index,last,"staff")==[last,b,a]
    assert bind(f"恢复#{last}的父版",list(index.values())).events==(a,)
    verify_dependencies(d,index,{"staff":last},pref)
    damaged=deepcopy(index)
    damaged[a]["candidate"]["sha"]="0"*64
    try:
        verify_dependencies(d,damaged,{"staff":last},pref)
    except ValueError:
        return dict(work=work["id"],timeline=events[::-1],parent=[last,a],staff=[last,b,a],blocked=True)
    raise AssertionError("indirect corruption went undetected")


if __name__=="__main__":
    root=OUT.parent/"g8"/"lineage"
    root.mkdir(parents=True,exist_ok=True)
    results=[run(w) for w in read(OUT/"works.json")]
    save(root/"summary.json",results)
    print(len(results))

