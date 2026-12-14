"""Regression plus one-turn paired recovery probes, independent of desktop UI."""
from g7c import OUT, read, save, ask, client, ROOT, asdict, Preferences, GoalSession, references, ThreadPoolExecutor

DEST=OUT.parent/"g7d"
PROMPT="""只输出JSON {"bindings":{"pages":"编号","staff":"编号"},"changes":{"priority":"省纸"}}。每个字段按当前请求指定各自的来源事件，禁止输出历史数值。"""


def run(pair):
    c,p=pair
    refs={r["event"]:r for r in references(c["score"],c["work"]["pid"])}
    rows=read(ROOT/p["id"]/"audit.json")["rows"]
    s=GoalSession(Preferences(**p["initial"]))
    regression=[]
    for t in p["turns"]:
        ids=s.route(t["request"],refs)
        regression.append(list(ids)==t["events"] and asdict(s.goal)==t["goal"])
    q=("沿用排练稿限制的总页数，舞台稿规定的谱表高度别降低，尽量少用纸。" if int(p["id"][1:])%2
       else "五线谱的最小高度照舞台那份，纸张数量上限跟排练那份一致，优先省纸。")
    t=p["turns"][5]
    before=Preferences(**p["turns"][4]["goal"])
    assert GoalSession(before).route(q,refs) is None
    obs=dict(current=asdict(before),versions=c["facts"],request=q)
    def call(n):
        path=DEST/f"{p['id']}-{n}.json"
        if not path.exists():
            save(path,ask(api,PROMPT,obs))
        reply=read(path)
        assert reply["observation"]==obs
        return reply["action"]
    a=call(0)
    result=dict(regression=sum(regression),retry=0)
    for level in range(4):
        b={}
        state=GoalSession(before)
        action=a
        for attempt in range(2):
            try:
                b=action["bindings"]
                if level and set(b)!={"pages","staff"}:
                    raise ValueError("缺少字段来源")
                if level:
                    state.apply(q,action["changes"],b,refs)
                else:
                    state.goal=before.propose(dict(tool="preferences",arguments=dict(action["changes"],
                        **{k:refs[v]["preferences"][k] for k,v in b.items()})))
                break
            except (KeyError,ValueError,TypeError) as ex:
                if level==3 and not attempt:
                    obs.update(previous=a,error=str(ex))
                    result["retry"]=1
                    action=call(1)
                    continue
                state.pending=q if level>=2 else ""
                break
        result[f"H{level}"]=not state.pending and asdict(state.goal)==t["goal"] and b==dict(zip(("pages","staff"),t["events"]))
        result[f"candidate{level}"]=bool(state.solve(rows,complete=True)[0])
    return result


if __name__=="__main__":
    DEST.mkdir(exist_ok=True)
    api=client()
    with ThreadPoolExecutor(6) as pool:
        results=list(pool.map(run,zip(read(ROOT/"plan.json")["cases"],read(OUT/"plan.json")["cases"])))
    save(DEST/"summary.json",results)
    print({k:sum(r[k] for r in results) for k in results[0]})
