"""Independent G9 scoring, using actual rendered boundaries and PDF fingerprints."""
from g9_render import OUT,read,sha,write_json


def turns(r):
    return [t["page_start"] for t in r["part"]["layout_metrics"]["turns"]]


def target(r):
    return r["part"]["layout_metrics"]["turns"][0]["rest_seconds"]


def evaluate(w):
    d=OUT/w
    pools={}
    costs={}
    for mode in ("global","local","extended"):
        data=read(d/(mode+".json"))
        base=data["base"]
        if mode=="global":
            assert len({tuple(a["params"]) for a in data["audit"] if not a["plan"]})==27
        for a in data["audit"]:
            key="auto" if mode=="global" and a["plan"] else mode
            costs[key]=costs.get(key,0)+1
        for a,r in zip([a for a in data["audit"] if a["accepted"]],data["rows"],strict=True):
            p=r["part"]
            assert a["file"]==p["file"] and sha(d/p["file"])==p["layout_metrics"]["pdf_sha256"]
            key="auto" if mode=="global" and a["plan"] else mode
            pools.setdefault(key,[]).append(r)
    result={}
    for label,options in dict(global_only=["global"],auto=["global","auto"],local=["local"],
            reflow=["extended"],local_plus=["local","extended"],combined=["global","auto","local","extended"]).items():
        rows=[r for key in options for r in pools.get(key,[])]
        valid=[r for r in rows if r["pages"]==base["pages"] and r["staff_mm"]>=base["staff_mm"]-.03
               and turns(r)[1:]==turns(base)[1:] and turns(r)[0]!=turns(base)[0]]
        rests=[target(r) for r in valid if target(r) is not None]
        best=min([(r["pages"],-r["staff_mm"]) for r in rows],default=None)
        result[label]=dict(cost=sum(costs.get(k,0) for k in options),accepted=len(rows),local=len(valid),
                           min_pages=best[0] if best else None,staff=-best[1] if best else None,
                           rest=max(rests,default=None),unique=len({turns(r)[0] for r in valid}),
                           known=len(rests),improved=bool(rests and target(base) is not None and max(rests)>target(base)))
    return dict(work=w,base=turns(base),rest=target(base),arms=result)


if __name__=="__main__":
    results=[evaluate(e["id"]) for e in read(OUT/"plan.json")["works"]]
    summary={}
    for label in results[0]["arms"]:
        rows=[x["arms"][label] for x in results]
        summary[label]=dict(coverage=sum(bool(r["local"]) for r in rows),
            pages=[r["min_pages"] for r in rows],matches=sum(
                (r["min_pages"],r["staff"])==(x["arms"]["combined"]["min_pages"],x["arms"]["combined"]["staff"])
                for x,r in zip(results,rows)),**{k:sum(r[k] for r in rows) for k in
                ("cost","accepted","local","unique","known","improved")})
        print(label,summary[label])
    write_json(OUT/"summary.json",dict(summary=summary,works=results))
