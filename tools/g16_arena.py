"""Teacher-forced dependency diagnostic on MemoryArena travel, not a trip planner."""
import ast
import difflib
import hashlib
import json
from pathlib import Path
import re

from score_parts.execution import FieldStore, walk

OUT=Path("output/g16")
DATA=Path("output/g10/arena.jsonl")
METRIC=Path("tmp/arena/env/env_systems/travel_planner_env/eval.py")
DAYS="first second third fourth fifth sixth seventh".split()


def metric():
    src=ast.parse(METRIC.read_text(encoding="utf8"))
    src.body=[f for f in src.body if (isinstance(f,ast.FunctionDef) and f.name in
              ("similarity","get_day","check_slot_pass")) or
              (isinstance(f,ast.Assign) and f.targets[0].id=="SIM_TH")]
    scope=dict(difflib=difflib)
    exec(compile(src,str(METRIC),"exec"),scope)
    return scope["check_slot_pass"]


def links(text):
    for line in text.splitlines():
        person=re.search(r"(?:join|same place as) (\w+)\.$",line)
        day=re.search(r"\b(\w+)[- ]day\b",line)
        slot=re.search(r"breakfast|lunch|dinner|accommodation|stay at the same place",line)
        if person and day and day[1] in DAYS and slot:
            yield person[1],(DAYS.index(day[1])+1,slot[0] if not slot[0].startswith("stay") else "accommodation")


def main():
    raw=DATA.read_bytes()
    assert hashlib.sha1(b"blob "+str(len(raw)).encode()+b"\0"+raw).hexdigest()=="e3953b64b9559f6343f0e55170238a6260e5e4ff"
    check=metric()
    traces=[]
    n=0
    for line in raw.splitlines():
        sample=json.loads(line)
        base=sample["base_person"]
        records={}
        store=FieldStore({})
        def observe(name,plan,parents):
            fields={(d["days"],k):v for d in plan for k,v in d.items() if k!="days"}
            records[name]=(fields,parents)
            store.update(fields)
        observe(base["name"],base["daily_plans"],{})
        for i,question in enumerate(sample["questions"]):
            n+=1
            name=re.match(r"I am (\w+)\.",question)[1]
            parents={}
            for anchor,key in links(question):
                parents[key]=anchor
                day,slot=key
                path=list(walk(anchor,records.get,lambda r:r[1].get(key)))
                # Make predictions before accessing this person's solution.
                preds=dict(base=records[base["name"]][0].get(key),latest=store.current().get(key),
                           named=path[0][1][0].get(key),origin=path[-1][1][0].get(key))
                correct={arm:check(sample["answers"][i],[{"days":day,slot:v}],day,slot)
                         for arm,v in preds.items()}
                traces.append(dict(id=sample["id"],round=i+1,slot=slot,hops=len(path),**correct))
            observe(name,sample["answers"][i],parents)
    summary=dict(rounds=n,groups=len(raw.splitlines()),metric=hashlib.sha256(METRIC.read_bytes()).hexdigest())
    for label,group in (("all",traces),("multi",[t for t in traces if t["hops"]>1])):
        summary[label]=dict(n=len(group),**{k:sum(t[k] for t in group) for k in ("base","latest","named","origin")})
    print(summary)
    (OUT/"arena.json").write_text(json.dumps(dict(summary=summary,traces=traces),indent=2))


if __name__=="__main__":
    main()
