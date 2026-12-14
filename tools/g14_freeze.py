"""G14 independent tasks. No evaluated policy or model is called by this file."""
from dataclasses import asdict
from random import Random
from pathlib import Path
from g14_pool import ROOT, sample, sha, read, write_json
from score_parts.layout_preferences import Preferences, resolve
from score_parts.task_memory import record, references

POLICY = ["layout_task","layout_relations","layout_router","task_memory","task_controller",
          "layout_preferences","task_state","layout_dialog"]
LABELS = "雪松 星河 琴弓 石榴 木棉 雾凇 七弦 晨光 渔火 银杏 竹海 暖阳 碧波 流萤 瓦蓝 琥珀 月桂 栀子 霜叶 夏雨".split()


def freeze_work(work, i):
    directory = ROOT / work["id"]
    assert sha(directory/"source.musicxml") == work["sha"]
    rows = read(directory/"audit.json")["rows"]
    info = dict(work=work, audit=sha(directory/"audit.json"))
    if not rows:
        return dict(**info, unavailable=True, tasks=[])
    for r in rows:
        assert r["part"]["id"]==work["pid"]
        assert sha(directory/r["part"]["file"])==r["part"]["layout_metrics"]["pdf_sha256"]
    lo = min(rows,key=lambda r:(r["pages"],-r["staff_mm"]))
    hi = max(rows,key=lambda r:r["staff_mm"])
    cap = max(r["pages"] for r in rows)
    # Slots selected before building graph. Path labels come from construction, not lineage().
    rng = Random(714+i)
    n = 16 + 4*(i%3)
    base,one,two,three,src,via,anchor,dup1,dup2 = sorted(rng.sample(range(n-1),9))
    spine = [anchor,three,two,one,base]
    parents = dict(zip(spine,spine[1:]))
    origin = {anchor:via,via:src}
    tag = LABELS[i]
    labels = {anchor:tag, dup1:"彩排留档", dup2:"彩排留档", base:"开场稿",src:"乐队稿"}
    score, ids, values = {}, [], []
    previous = rows[-1]["part"]
    for j in range(n):
        row = lo if j in (anchor,via,src,one,three) else hi if j in (base,two) else rng.choice(rows)
        prefs = dict(pages=row["pages"],staff=int(row["staff_mm"]*100)/100)
        if j==src and prefs["staff"] > 0.2:
            prefs["staff"] = round(prefs["staff"]-0.13,2)
        if j in origin:
            prefs["staff"] = values[origin[j]]["staff"]
        p = parents.get(j, rng.randrange(j) if j else None)
        name = labels.get(j, f"试印稿{j}号")
        part = dict(row["part"], layout_preferences=prefs,
                    preference_history=[dict(request="命名为"+name+"版",preferences=prefs)])
        record(score,directory,previous,part,parent_event=ids[p] if p is not None else None,
               origins={"staff":ids[origin[j]]} if j in origin else {})
        ids.append(score["task_graphs"][work["pid"]]["head"])
        values.append(prefs)
        previous = part
    index = {r["event"]:r for r in references(score, work["pid"])}
    for ref in index.values():
        ref.pop("time")
        c = ref["candidate"]
        ref["candidate"] = {k:c[k] for k in ("file","sha","pages")}
    assert len(index)==n
    start = dict(pages=cap,priority="大谱表",secondary="省纸")
    grant = f"{cap}页排不下才允许{cap+1}页"
    edits = [grant, "取消加页授权"] + ([grant] if i%2 else [])
    active = cap+1 if i%2 else 0
    tasks = []
    def add(kind, text, field=None, slots=(), *, target=None, sources=None, fault=None):
        if field:
            sources = {field:ids[slots[-1]]}
            target = dict(start, **{field:values[slots[-1]][field]})
        goal = Preferences(**target) if target else None
        top = resolve(rows,goal,complete=True)[0][0] if goal else None
        tasks.append(dict(kind=kind,text=text, goal=asdict(goal) if goal else None,
                          sources=sources or {},path=[ids[j] for j in slots],
                          sha=top["part"]["layout_metrics"]["pdf_sha256"] if top else None,
                          fault=fault))
    name = tag+"版"
    key = "#"+ids[anchor]
    for depth, q in enumerate([
        f"麻烦照{name}的父稿设定总页数。",
        f"从{key}向上两层，取那一稿的页数限制。",
        f"纸张数量按{name}上溯三代的标准。",
        f"沿用{key}往上4级时的页数封顶。"],1):
        add(f"depth{depth}",q,"pages",spine[:depth+1])
    add("origin",f"五线谱最低高度请按{name}的原始出处来。","staff",[anchor,via,src])
    page_words = ["印出来至多能占几张纸","整份最多能排多少面","打印时整份纸面的数量上限","允许占用的总面数"]
    staff_words = ["那五根线整体最小多高","最上和最下那两根线之间的最低距离",
                   "五根平行线从顶到底的最小高度","最外两条线之间至少有多高"]
    depth = i%4+1
    level = ["父版","上两级","往上三代","向上四层"][depth-1]
    add("implicit_pages", f"{page_words[(i//4)%4]}，跟{name}{level}的设置走。","pages",spine[:depth+1])
    add("implicit_staff", f"按{name}{level}的要求设定{staff_words[(i//3)%4]}。","staff",spine[:depth+1])
    add("implicit_origin", f"{staff_words[i%4]}，照{name}最早的出处来。","staff",[anchor,via,src])
    add("direct", "继承开场稿版全部限制，选最省纸的", target=dict(values[base],priority="省纸"),
        sources={"pages":ids[base],"staff":ids[base]})
    add("combine","组合开场稿版的页数上限和乐队稿版的谱表下限，省纸优先",
        target=dict(pages=values[base]["pages"],staff=values[src]["staff"],priority="省纸"),
        sources=dict(pages=ids[base],staff=ids[src]))
    add("ordinary","尽量少页", target=dict(start,priority="省纸",fallback_pages=active))
    add("grant","加页授权有效就优先大谱表，否则优先省纸",
        target=dict(start,priority="大谱表" if active else "省纸",fallback_pages=active))
    add("ambiguous", "总页数照彩排留档版的父稿定。")
    add("unclear",f"照{name}上两级的那个限制办。")
    add("mixed", f"页数按{name}的父稿，另外允许多一页。")
    add("bad_pdf", f"总页数用{name}向上两层的限制。",fault=dict(kind="replace_pdf",event=ids[three]))
    add("broken", f"五线谱下限跟{name}的最初来源。",fault=dict(kind="missing",event=ids[via]))
    add("too_deep", f"页数取{key}往上{n+1}层。")
    return dict(**info,initial=start,edits=edits,index=index,tasks=tasks)


def main():
    works = sample()
    cases = [freeze_work(w,i) for i,w in enumerate(works)]
    plan = dict(sample=sha(ROOT/"sample.json"), cases=cases, policies={
        k:sha(Path(f"src/score_parts/{k}.py")) for k in POLICY},
        generator=sha(Path(__file__)), runner=sha(Path("tools/g14_baseline.py")),
        protocol="One decision per independent branch. Simulate user acceptance. Exact goal, field sources, "
                 "path, authorization and committed top PDF required. Negative requires no edit or write. "
                 "Include unavailable works separately. A grouping by work, no model during baseline.",
        gate="Any wrong write, failed dependency guard or accepted invalid edit stops expansion. "
             "Otherwise C evaluates all relation requests reaching field-only fallback (including negatives) "
             "if any missed positive is eligible; 1 call per unique input, no retries. A only for the same "
             "eligible probes when graph traversal errors remain, otherwise defer A to a distinct design.")
    path = ROOT/"plan.json"
    if not path.exists():
        write_json(path,plan)
    assert read(path)==plan
    frozen = dict(sha=sha(path), works=len(works), tasks=sum(len(c["tasks"]) for c in cases),
                  unavailable=[c["work"]["id"] for c in cases if not c["tasks"]])
    if not (ROOT/"freeze.json").exists():
        write_json(ROOT/"freeze.json",frozen)
    assert read(ROOT/"freeze.json")==frozen
    print(frozen)


if __name__=="__main__":
    main()

