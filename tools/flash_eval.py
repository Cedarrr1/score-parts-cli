"""Frozen paired preference and dialogue replay."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
from pathlib import Path
import json
import random
from score_parts.flash_layout import ask, client, SCHEMA, SKILL, MODEL
from score_parts.layout_preferences import Preferences

ROOT = Path("output/flash-v1")


def save(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf8")
    tmp.replace(path)


def cases():
    for i in range(20):
        n = 2 + i % 5
        mm = 4 + i / 10
        tag = ["排练版", "第一小提琴", "演出版", "这份分谱"][i//5]
        yield "single", f"{tag}最多{n}页", dict(pages=n)
        yield "multi", f"{tag}控制在{n}页以内，谱表不能低于{mm}毫米", dict(pages=n,staff=mm)
        yield "soft", f"{tag}最好{n}页以内，不过大谱表优先", dict(preferred_pages=n,priority="大谱表")
        yield "boundary", f"{tag}不要缩到{mm}mm以下", dict(staff=mm)
        yield "conditional", f"{tag}只有{n}页排不下才允许{n+1}页", None
        yield "ambiguous", f"{tag}第{n}页能否更舒服些？", None


def dialogues():
    for i in range(60):
        n = i % 10 + 2
        mm = 4 + i % 10 / 10
        first = (f"最多{n}页", dict(pages=n))
        second = (f"谱表至少{mm}毫米", dict(staff=mm))
        third = [(f"翻页至少{n}秒",dict(rest=n)), (f"页数上限改成{n+1}页",dict(pages=n+1)),
                 ("撤回上一轮的修改",dict(staff=0)), (f"如果达不到才接受{n+1}页",None),
                 ("同时要求最多一页且至少两页",None), ("不喜欢这个版本，改为大谱表优先",dict(priority="大谱表"))][i//10]
        yield [first,second,third]


def guarded(action, text):
    if action.get("tool") == "preferences":
        if any(word in text for word in ("只有","如果","才允许","才接受")):
            return dict(tool="clarify",arguments=dict(message="是否已确认原要求无法满足？"))
        try:
            Preferences().propose(action)
        except ValueError:
            return dict(tool="clarify",arguments=dict(message="请确认约束"))
    return action


def check(action, expected):
    args = action.get("arguments")
    if expected is None:
        return action.get("tool") == "clarify" and isinstance(args,dict) and bool(args.get("message"))
    return action.get("tool") == "preferences" and args == expected


def rule(text):
    try:
        p = Preferences().update(text)
        return dict(tool="preferences", arguments={k:v for k,v in asdict(p).items() if v != getattr(Preferences(),k)})
    except ValueError as ex:
        return dict(tool="clarify", arguments=dict(message=str(ex)))


def run(job):
    stage, i, mode, turns = job
    path = ROOT / f"{stage}-{i:03}-{mode}.json"
    if path.exists():
        return
    state = gold = Preferences()
    log, trace = [], []
    for text, expected in turns:
        obs = dict(request=text)
        if mode != "full":
            obs["current"] = asdict(state)
        if mode == "full" or (mode in ("retrieve","protected") and any(k in text for k in ("撤回","上一轮","上次"))):
            obs["history"] = log.copy()
        reply = ask(api, SCHEMA if mode == "direct" else SCHEMA + "\n" + SKILL, obs)
        action = reply["action"]
        safe = guarded(action,text)
        if mode == "protected":
            action = safe
        if expected is not None:
            gold = replace(gold, **expected)
        try:
            state = state.propose(action)
        except ValueError:
            pass
        log.append(dict(request=text, action=action))
        trace.append(dict(reply=reply, expected=expected, actual=asdict(state), gold=asdict(gold),
                          correct=check(action,expected) and state==gold,
                          guarded=check(safe,expected), safe=safe))
    save(path,trace)


if __name__ == "__main__":
    ROOT.mkdir(exist_ok=True)
    jobs = [("m3",i,m,[(t,g)]) for i,(_,t,g) in enumerate(cases()) for m in ("direct","skill")]
    jobs += [("m4",i,m,ts) for i,ts in enumerate(dialogues()) for m in ("full","state","retrieve")]
    freeze = dict(jobs=jobs,model=MODEL,schema=SCHEMA,skill=SKILL,cases=list(cases()))
    manifest = ROOT / "registration.json"
    if manifest.exists():
        assert json.loads(manifest.read_text(encoding="utf8")) == json.loads(json.dumps(freeze))
    else:
        save(manifest,freeze)
    api = client()
    random.Random(1212).shuffle(jobs)
    with ThreadPoolExecutor(8) as pool:
        for i, _ in enumerate(pool.map(run,jobs),1):
            if i%30==0:
                print(i,flush=True)

