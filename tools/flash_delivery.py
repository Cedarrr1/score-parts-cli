"""Five-arm replay. The oracle is used only after the decision."""
from flash_eval import ROOT, SCHEMA, Preferences, ask, client, rule, save, json, Path, ThreadPoolExecutor, random
from score_parts.layout_preferences import select

DATA = Path("output/layout-spacing/multi")
POLICY = """乐谱排版。只返回JSON。按用户目标挑选通过检查的候选，数字是硬门槛。
可执行 {"tool":"render","layout":[60,12,0]} 试排一个未见组合，缩放60/65/70，边距12/15/18，间距0/4/12。
或 {"tool":"inspect","id":0} 查已见候选翻页休止，单页无需翻页。
或 {"tool":"finish","id":0} 交付已见候选。无法核实则 {"tool":"handoff"}。
优先满足用户要求，省纸时同页选大谱表，大谱表时同高度选少页。最多追加三次试排。"""


def eligible(row):
    return row["hard"] and not row["findings"] and row["staff_mm"] is not None


def agent(text, grid, guarded):
    trace, seen, inspected = [], [(70,18,4)], set()
    feedback = ""
    pref = None
    if guarded:
        parse = ask(api, SCHEMA, dict(request=text))
        trace.append(parse)
        try:
            pref = Preferences().propose(parse["action"])
        except ValueError:
            return None, trace, 0, "clarify"
    for step in range(6):
        obs = dict(request=text, remaining=4-len(seen), actions_left=6-step, feedback=feedback, candidates=[])
        for i,k in enumerate(seen):
            row = grid[k]
            info = dict(id=i,layout=k,pages=row["pages"],staff_mm=row["staff_mm"],passed=bool(eligible(row)))
            if i in inspected:
                info["rest"] = row["rest"]
            obs["candidates"].append(info)
        result = ask(api, POLICY, obs)
        trace.append(result)
        action = result["action"]
        tool = action.get("tool")
        i = action.get("id")
        feedback = "动作无效或重复，请选择其他操作"
        if tool == "handoff":
            return None,trace,len(seen)-1,"handoff"
        if tool == "render":
            layout = action.get("layout")
            if isinstance(layout,list) and all(type(v) is int for v in layout):
                k = tuple(layout)
                if k in grid and k not in seen and len(seen)<4:
                    seen.append(k)
                    feedback = ""
        elif type(i) is int and 0 <= i < len(seen):
            if tool == "inspect" and i not in inspected:
                inspected.add(i)
                feedback = ""
            elif tool == "finish":
                row = grid[seen[i]]
                if guarded and (not eligible(row) or not select([row],pref) or
                                (pref.rest and row["pages"]>1 and i not in inspected)):
                    feedback = "此候选未通过检查、约束或证据不完整"
                    continue
                return seen[i],trace,len(seen)-1,"finish"
    return None,trace,len(seen)-1,"budget"


def execute(job):
    i, rep, mode, work, text, gold = job
    path = ROOT / f"m5-{i:02}-{rep}-{mode}.json"
    if path.exists():
        return
    grid = grids[work]
    rows = [r for r in grid.values() if eligible(r)]
    trace = []
    if mode in ("agent","guard"):
        key, trace, renders, status = agent(text,grid,mode=="guard")
    else:
        if mode == "workflow":
            trace.append(ask(api,SCHEMA,dict(request=text)))
            action = trace[0]["action"]
        else:
            action = rule(text)
        try:
            pref = Preferences() if mode=="fixed" else Preferences().propose(action)
            best = select(rows,pref)
        except ValueError:
            best = []
        key = tuple(best[0]["layout"]) if best else None
        renders = 26
        status = "finish" if key else "handoff"
    required = Preferences(**gold)
    options = select(rows,required)
    valid = bool(key and eligible(grid[key]) and select([grid[key]],required))
    def quality(row):
        pair = (-row["pages"],row["staff_mm"])
        return pair[::-1] if required.priority=="大谱表" else pair
    optimal = valid and quality(grid[key]) == quality(options[0])
    save(path,dict(job=job,trace=trace,key=key,status=status,renders=renders,valid=valid,
                   feasible=bool(options),optimal=optimal,success=optimal or
                   (not options and status=="handoff"), violation=bool(key and not valid)))


if __name__ == "__main__":
    grids = {}
    jobs = []
    for i,file in enumerate(sorted(DATA.glob("*.json"))):
        grids[file.stem] = {tuple(r["layout"]):r for r in json.loads(file.read_text(encoding="utf8"))}
        text, gold = [("省纸",dict(priority="省纸")),("大谱表优先",dict(priority="大谱表")),
                      ("谱表至少5毫米，省纸",dict(staff=5,priority="省纸")),
                      ("翻页至少2秒，省纸",dict(rest=2,priority="省纸"))][i%4]
        for mode in ("fixed","rule","workflow","agent","guard"):
            for rep in range(3):
                jobs.append((i,rep,mode,file.stem,text,gold))
    assert len(grids)==52
    manifest = ROOT/"delivery-plan.json"
    frozen = dict(policy=POLICY,jobs=jobs)
    if manifest.exists():
        assert json.loads(manifest.read_text(encoding="utf8")) == json.loads(json.dumps(frozen))
    else:
        save(manifest,frozen)
    api = client()
    random.Random(1212).shuffle(jobs)
    with ThreadPoolExecutor(8) as pool:
        for i,_ in enumerate(pool.map(execute,jobs),1):
            if i%100==0:
                print(i,flush=True)

