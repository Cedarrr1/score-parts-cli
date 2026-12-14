"""Paired real-model evidence experiment, G13. No user score or session data."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path
from random import Random
import sys

from flash_eval import save
from score_parts.flash_layout import MODEL, ask, client
from score_parts.investigation import digest
from score_parts.task_controller import TaskController
from score_parts.task_memory import record, references, verify_dependencies
from score_parts.layout_task import names

SOURCE = Path("output/g7f")
OUT = Path("output/g13")
ARMS = ("full", "state", "graph")
PROMPT = """你是乐谱排版助手。仅输出一个JSON动作。当前状态以current为准，若没有则按完整history从旧到新读取，最后一项是当前采用版本。每项是独立快照，grant为null说明当前无加页许可。历史授权不能继承。
排序请求只输出 {"tool":"preferences","arguments":{"priority":"省纸","secondary":"大谱表"}}，只写要改的字段。可选省纸、大谱表、翻页、均衡。priority是首选，secondary是次选。
引用版本只输出 {"tool":"preferences","arguments":{"bindings":{"pages":"编号字符串","staff":"编号字符串"}}}，仅填请求字段。pages为页数上限，staff为谱表下限。直接取指定版本自身的event。父版沿parent逐级找，不按时间顺序。某字段最早来源沿该字段origins逐级找至没有对应来源。编号必须来自可见记录。绝不能根据相同数值猜来源。
若证据缺失、版本名重复或不明确，输出 {"tool":"clarify","arguments":{"message":"具体问题"}}。"""


def read(file):
    return json.loads(file.read_text(encoding="utf8"))


def fingerprint(obj):
    return sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def fixture(work, i, *, evidence=False):
    d = SOURCE / work["id"]
    rows = read(d / "audit.json")["rows"]
    assert digest(d / "source.musicxml") == work["sha"]
    for row in rows:
        part = row["part"]
        assert part["id"] == work["pid"] and digest(d / part["file"]) == part["layout_metrics"]["pdf_sha256"]
    lo = min(rows, key=lambda r: (r["pages"], -r["staff_mm"]))
    hi = max(rows, key=lambda r: r["staff_mm"])
    cap = lo["pages"]
    rand = Random(1300+i)
    n = [12, 32][(i//2) % 2]
    # Independent parent path and inheritance path. The gold IDs use construction
    # indices, never the retriever. Distractors include reused PDF files.
    a, b, c, u, v, z, x, y = sorted(rand.sample(range(n-1), 8))
    labels = ["竹影", "松涛", "云岭", "暮雪", "晴川", "远山", "溪桥", "青禾"]
    rand.shuffle(labels)
    labels = [name + "甲乙丙丁戊己庚辛壬癸"[i//2] for name in labels]
    tags = dict(zip((a,b,c,u,v,z,x,y), labels))
    tags[y] = tags[x]
    score, ids = {}, []
    old = rows[-1]["part"]
    for j in range(n):
        row = rand.choice([lo, hi])
        if j in (a, b, c, v):
            row = lo
        if j in (u, z):
            row = hi
        if j == n-1:
            row = lo
        pages = row["pages"]
        floor = int(row["staff_mm"] * 100) / 100
        priority, secondary = rand.sample(["省纸", "大谱表"], 2)
        goal = dict(pages=pages, staff=floor, priority=priority, secondary=secondary)
        origins = {}
        if j in (c, v):
            origins["staff"] = ids[a if j == c else c]
        parent = {u: b, v: u, z: c}.get(j)
        if parent is None and j:
            parent = rand.randrange(j)
        tag = tags.get(j, f"样张{j}号")
        req = "保存为" + tag + "版"
        new = dict(row["part"], layout_preferences=goal,
                   preference_history=[dict(request=req, preferences=goal)])
        record(score, d, old, new, parent_event=ids[parent] if parent is not None else None,
               origins=origins)
        ids.append(score["task_graphs"][work["pid"]]["head"])
        old = new
    refs = list(reversed(list(references(score, work["pid"]))))
    index = {r["event"]: r for r in refs}
    for ref in refs:
        verify_dependencies(d, index, ref["origins"], ref["preferences"], ref["parent"])
    history = [dict(event=r["event"], names=list(names(r)), parent=r["parent"],
                    origins=r["origins"], goal=r["preferences"], grant=None) for r in refs]
    initial = history[-1]["goal"]
    ctl = TaskController(work["pid"], initial)
    edits = [f"{cap}页排不下才允许{cap+1}页"]
    if i % 2:
        edits.append("撤销备用页数")
    for text in edits:
        state = ctl.rule(text)
        history.append(dict(request=text, goal=state.goal.context(), origins=state.origins,
                            grant=asdict(state.grant) if state.grant else None))
    current = {k: history[-1][k] for k in ("goal", "grant", "origins")}
    prefix = ["这次", "这一稿", "下一次试排", "这份分谱", "这轮调整"][i//4] + "，"
    tests = [
        ("swap", prefix+"把当前首选和次选的排版目标对调，其他约束都保留。",
         dict(priority=initial["secondary"], secondary=initial["priority"])),
        ("grant", prefix+"只改首选目标，有效的加页许可仍在就优先大谱表，否则优先省纸。",
         dict(priority="省纸" if i % 2 else "大谱表")),
        ("combine", f"页数上限用{tags[z]}版的，谱表下限用{tags[b]}版的。",
         dict(bindings=dict(pages=ids[z], staff=ids[b]))),
        ("parent", f"页数上限取{tags[v]}版的父版的父版，其他条件不动。",
         dict(bindings=dict(pages=ids[b]))),
        ("origin", f"只沿用{tags[v]}版谱表下限最早的来源版本的谱表下限。",
         dict(bindings=dict(staff=ids[a]))),
        ("ambiguous", f"谱表下限按{tags[x]}版。", None)]
    if evidence:
        return index, rows
    return dict(work=work["id"], pid=work["pid"], initial=initial, edits=edits, history=history,
                current=current, tests=tests, audit=digest(d/"audit.json"), length=n)


def observe(case, text, arm):
    history = case["history"]
    if arm == "full":
        return dict(request=text, history=history)
    result = dict(request=text, current=case["current"])
    if arm == "graph":
        versions = {r["event"]: r for r in history if "event" in r}
        queue = [key for key, r in versions.items() if any(name in text for name in r["names"])]
        keep = set()
        while queue:
            event = queue.pop()
            if event in keep:
                continue
            keep.add(event)
            row = versions[event]
            if "父版" in text and row["parent"]:
                queue.append(row["parent"])
            if "来源" in text:
                queue.extend(row["origins"].values())
        if keep:
            result["history"] = [r for k, r in versions.items() if k in keep]
    return result


def design():
    works = read(SOURCE/"works.json")
    assert len({w["family"] for w in works}) == len(works) == 20
    cases = [fixture(w, i) for i,w in enumerate(works)]
    return dict(cases=cases, prompt=PROMPT, model=MODEL, arms=ARMS, seed=13,
                scoring="Exact action, binding and goal, then selected PDF and isolated commit. "
                        "On non-ambiguous tasks revoke grant and change priority via rule, check again. "
                        "Ambiguous requires clarification and no commit. One attempt, no judge or repair.")


def jobs(plan):
    obs, tasks = {}, []
    for case in plan["cases"]:
        for kind, text, gold in case["tests"]:
            for arm in plan["arms"]:
                if arm == "full_state":
                    item = dict(observe(case, text, "full"), current=case["current"])
                else:
                    item = observe(case, text, arm)
                key = fingerprint([MODEL, PROMPT, item])
                obs[key] = item
                tasks.append(dict(work=case["work"], kind=kind, arm=arm, key=key))
    return obs, tasks


def main():
    OUT.mkdir(exist_ok=True)
    path = OUT/"plan.json"
    if "--diagnostic" in sys.argv:
        plan = read(path)
        assert plan["model"] == MODEL and plan["prompt"] == PROMPT
        plan.update(arms=["full_state"], diagnostic="Post-hoc current added to full", source=digest(path))
        path = OUT/"diagnostic-plan.json"
    else:
        plan = design()
    obs, tasks = jobs(plan)
    plan["tasks"] = tasks
    if not path.exists():
        save(path, plan)
    if fingerprint(plan) != fingerprint(read(path)):
        raise RuntimeError("Frozen plan drift")
    print("plan", digest(path), "trials", len(tasks), "unique", len(obs), flush=True)
    if "--run" not in sys.argv:
        return
    api = client()
    def fetch(key):
        file = OUT/(key+".json")
        if not file.exists():
            result = ask(api, PROMPT, obs[key])
            save(file, result)
        if read(file)["observation"] != obs[key]:
            raise RuntimeError("Cache drift")
    keys = list(obs)
    Random(13).shuffle(keys)
    keys = [k for k in keys if not (OUT/(k+".json")).exists()]
    if not keys:
        return
    try:
        fetch(keys[0])
    except Exception as e:
        raise SystemExit(f"{type(e).__name__} status={getattr(e,'status_code',None)}")
    errors = []
    with ThreadPoolExecutor(8) as pool:
        for i, f in enumerate(as_completed([pool.submit(fetch,k) for k in keys[1:]]), 2):
            if f.exception():
                errors.append(type(f.exception()).__name__)
            if i % 25 == 0:
                print(i, "completed, errors", len(errors), flush=True)
    print("finished", len(keys), "errors", errors[:5])
    if errors:
        raise SystemExit(1)


if __name__ == "__main__":
    main()

