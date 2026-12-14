"""Bind explicit version requests before invoking a model."""
from dataclasses import dataclass, replace
import re
from .execution import FieldStore
from .layout_preferences import Preferences, revokes_extra


def historical_preferences(values):
    return Preferences(**dict(values, fallback_pages=0))


@dataclass(frozen=True)
class PageGrant:
    cap: int
    limit: int
    request: str


def compile_fields(current, text, args, bindings, refs):
    """Only copy the named field from a verified version, never its grant."""
    if not isinstance(bindings, dict) or not bindings or not isinstance(args, dict):
        raise ValueError("请指定各字段的来源版本")
    if set(bindings) - {"pages","staff","rest"} or set(bindings) & set(args):
        raise ValueError("历史字段来源冲突")
    if "fallback_pages" in args:
        raise ValueError("加页授权须单独确认")
    values = {}
    for field,event in bindings.items():
        if not isinstance(event,str) or event not in refs:
            raise ValueError("请核实历史版本编号")
        value = refs[event]["preferences"].get(field)
        if type(value) not in (int,float) or value <= 0:
            raise ValueError("历史版本缺少明确的字段下限或上限")
        values[field] = value
    base = model_goal(current,text,args,historical=True)
    return base.propose(dict(tool="preferences",arguments=values))


@dataclass
class GoalSession:
    goal: Preferences
    grant: PageGrant | None = None
    pending: str = ""

    def route(self, text, refs):
        """Resolve unambiguous commands before considering a model suggestion."""
        self.pending = text
        task = bind(text,list(refs.values()))
        if task:
            if task.op not in ("inherit","combine"):
                raise ValueError("请使用对应的历史操作")
            self.goal,self.grant,self.pending = task.preferences,None,""
            return task.events
        if re.fullmatch(r"(?:谱表最低[0-9.]+毫米|(?:如果|只有)?\d+页排不下[，,]?(?:才)?允许\d+页)[。]?",text) or revokes_extra(text):
            pref = self.goal.update(text)
            self.apply(text,{k:v for k,v in vars(pref).items() if v != getattr(self.goal,k)}, {},refs)
            return ()
        return None

    def apply(self, text, args, bindings, refs, *, historical=False):
        self.pending = text
        if revokes_extra(text):
            candidate = replace(self.goal, fallback_pages=0)
        elif bindings:
            candidate = compile_fields(self.goal,text,args,bindings,refs)
        else:
            candidate = model_goal(self.goal,text,args,historical=historical)
        grant = self.grant
        if not candidate.fallback_pages:
            grant = None
        elif not grant or (grant.cap,grant.limit)!=(candidate.pages,candidate.fallback_pages):
            stated = replace(self.goal,fallback_pages=0).update(text)
            if (stated.pages,stated.fallback_pages)!=(candidate.pages,candidate.fallback_pages):
                raise ValueError("缺少本轮明确授权")
            grant = PageGrant(candidate.pages,candidate.fallback_pages,text)
        self.goal,self.grant,self.pending = candidate,grant,""
        return candidate

    def solve(self, rows, *, complete):
        from .layout_preferences import resolve
        if self.pending:
            return [], "请先澄清未完成的请求"
        if self.goal.fallback_pages and self.grant is not None and (
                self.grant.cap, self.grant.limit) != (self.goal.pages, self.goal.fallback_pages):
            return [], "授权范围已变化，请重新确认"
        if self.goal.fallback_pages and not self.grant:
            return resolve(rows,replace(self.goal,fallback_pages=0),complete=complete)
        return resolve(rows,self.goal,complete=complete)


class FieldHistory(FieldStore):
    """Session-only value and source stacks. A revoked grant is never a stack entry."""
    labels = {"页数":"pages", "谱表高度":"staff", "翻页休止":"rest", "优先目标":"priority"}

    def __init__(self, initial, origins=None):
        super().__init__({k:v for k,v in vars(initial).items() if k!="fallback_pages"}, origins)

    def record(self, goal, bindings=None):
        self.update({k:getattr(goal,k) for k in self.stacks}, bindings)

    def undo(self, label, goal):
        key = self.labels[label]
        self.record(goal)
        change = {key:self.revert(key)}
        if key == "pages":
            change["fallback_pages"] = 0
        return replace(goal, **change)


def model_goal(current, text, args, *, historical=False):
    """The model can propose goals but cannot create an extra-page grant."""
    if revokes_extra(text):
        return replace(current, fallback_pages=0)
    if not historical and re.search(r"如果|只有|排不下|无解|不够|做不到|不行|无法满足",text):
        explicit = current.update(text)
        if not explicit.fallback_pages or not re.search(r"排不下|无解|不够|做不到|不行|无法满足",text):
            raise ValueError("请单独确认加页条件")
        return explicit
    proposed = current.propose(dict(tool="preferences", arguments=args)) if args else current
    allowed = 0 if historical or proposed.pages != current.pages else current.fallback_pages
    if args.get("fallback_pages") and proposed.fallback_pages != allowed:
        raise ValueError("请用备用页数控件单独确认加页授权")
    if current.pages and (not proposed.pages or proposed.pages > current.pages):
        try:
            stated = current.update(text)
        except ValueError:
            stated = None
        if not stated or stated.pages != proposed.pages or stated.fallback_pages:
            raise ValueError("请单独确认放宽原页数上限")
    return replace(proposed, fallback_pages=allowed)


@dataclass(frozen=True)
class LayoutTaskSpec:
    op: str
    preferences: Preferences
    events: tuple
    focus: int = 0


def names(ref):
    for text in ref["requests"]:
        match = re.match(r"(?:这版用于|保存为|命名为)([\w]+?)(?:版)?(?:[，。]|$)", text)
        if match:
            yield match[1]


def bind(text, refs):
    text = text.strip().rstrip("。")
    index = {}
    for r in refs:
        for name in set(names(r)):
            index.setdefault(name, []).append(r)
    def lookup(key):
        hits = ([r for r in refs if r["event"] == key[1:]] if key.startswith("#")
                else index.get(key, []))
        if len(hits) != 1:
            raise ValueError(f"请明确 {key} 对应的版本编号")
        return hits[0]
    token = r"(#\d+|\w+?)(?:版)?"
    ancestor = re.fullmatch(r"恢复"+token+r"的(父版|上一级|上两级|上三级)",text)
    if ancestor:
        from .task_memory import lineage
        depth={"父版":1,"上一级":1,"上两级":2,"上三级":3}[ancestor[2]]
        path=lineage({r["event"]:r for r in refs},lookup(ancestor[1])["event"])
        if depth>=len(path):
            raise ValueError("缺少对应层级的父版记录")
        text="恢复#"+path[depth]
    pair = re.fullmatch(r"页数(?:按|取|沿用)(.+?)，谱表下限(?:按|取|沿用)(.+?)，(?:优先省纸|省纸优先)",text)
    if pair:
        text = f"组合{pair[1]}的页数上限和{pair[2]}的谱表下限，省纸优先"
    patterns = {
        "restore": r"(?:恢复|回到)" + token + r"(?:时采用的版本)?",
        "combine": r"组合"+token+r"的页数上限和"+token+r"的谱表下限，省纸优先",
        "inherit": r"继承"+token+r"全部限制，选最省纸的",
        "fallback": r"沿用"+token+r"限制，谱表最低(\d+(?:\.\d+)?)毫米，只有排不下时才允许多一页",
        "local": r"(?:仅调整|只改)"+token+r"第(\d+)页之后的翻页，其他页界锁定",
    }
    for op, pattern in patterns.items():
        m = re.fullmatch(pattern, text)
        if not m:
            continue
        a = lookup(m[1])
        events = (a["event"],)
        pref = historical_preferences(a["preferences"])
        focus = 0
        if op == "combine":
            b = lookup(m[2])
            events += (b["event"],)
            pref = Preferences(pages=pref.pages, staff=b["preferences"].get("staff",0),priority="省纸")
            if not pref.pages or not pref.staff:
                raise ValueError("缺少明确的历史门槛")
        elif op == "inherit":
            pref = replace(pref,priority="省纸")
        elif op == "local":
            focus = int(m[2])
            if not 0 < focus < a["candidate"]["pages"]:
                raise ValueError("参考版没有该页界")
        elif op == "fallback":
            if not pref.pages or not float(m[2]):
                raise ValueError("请明确页数或谱表下限")
            pref = replace(pref,staff=float(m[2]),fallback_pages=pref.pages+1)
        return LayoutTaskSpec(op,pref,events,focus)

