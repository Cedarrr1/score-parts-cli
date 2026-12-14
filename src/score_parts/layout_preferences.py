"""Local preference updates and evidence-aware layout selection."""
from dataclasses import dataclass, replace
import re


@dataclass(frozen=True)
class Preferences:
    pages: int = 0
    staff: float = 0
    rest: float = 0
    priority: str = "均衡"
    preferred_pages: int = 0
    preferred_staff: float = 0
    preferred_rest: float = 0
    fallback_pages: int = 0
    secondary: str = "无"

    def context(self):
        return {k: v for k, v in vars(self).items() if v and v != "无"}

    def propose(self, action):
        args = action.get("arguments")
        if not isinstance(args, dict) or not args:
            raise ValueError("未收到可核实的偏好")
        if action.get("tool") == "clarify":
            raise ValueError(str(args.get("message", "请确认排版要求")))
        if action.get("tool") != "preferences":
            raise ValueError("服务未返回有效的排版偏好")
        for key, value in args.items():
            if key == "priority" and value in ("均衡", "省纸", "大谱表", "翻页"):
                continue
            if key == "secondary" and value in ("无", "省纸", "大谱表", "翻页"):
                continue
            if key in ("pages", "preferred_pages", "fallback_pages") and type(value) is int and 0 <= value <= 9999:
                continue
            if (key in ("staff", "rest", "preferred_staff", "preferred_rest") and type(value) in (float, int)
                    and 0 <= value <= 9999 and round(value, 2) == value):
                continue
            raise ValueError("偏好字段或数值无效，请使用数值控件确认")
        if "pages" in args and "fallback_pages" not in args:
            args = dict(args, fallback_pages=0)
        result = replace(self, **args)
        if result.fallback_pages and not 0 < result.pages < result.fallback_pages:
            raise ValueError("备用页数须大于原页数上限")
        return result

    def update(self, text, reference=None):
        changes = {}
        if revokes_extra(text):
            return replace(self, fallback_pages=0)
        text = text.lower().translate(str.maketrans("一二三四五六七八九", "123456789"))
        conditional = re.fullmatch(
            r"(?:如果|只有)?(?:(\d+)页)?(?:无法满足|排不下|做不到|不够|无解|不行)[，, ]*(?:才)?(?:可以接受|允许|接受|可以|就接受|放宽到)(\d+)页[。 ]*", text.strip())
        if conditional:
            pages = int(conditional[1] or self.pages)
            fallback = int(conditional[2])
            if not 0 < pages < fallback <= 9999 or self.pages and self.pages != pages:
                raise ValueError("请先确认原页数上限和备用页数")
            return replace(self, pages=pages, fallback_pages=fallback)
        for clause in re.split(r"[,，。；;]", text):
            if not clause.strip():
                continue
            before = changes.copy()
            extra = re.fullmatch(r"(?:最多|可以|允许)?(?:增加|多)(\d+)页", clause.strip())
            if extra or clause.strip() in ("不要再缩小谱表", "谱表不能再小"):
                if reference is None:
                    raise ValueError("请先选择参考候选")
                if extra:
                    changes.update(pages=reference["pages"] + int(extra[1]), fallback_pages=0)
                else:
                    changes["staff"] = max(self.staff, int(reference["staff_mm"] * 100) / 100)
                continue
            if re.search(r"不限页数|不限制页数|页数不限", clause):
                changes.update(pages=0, preferred_pages=0, fallback_pages=0)
            if re.search(r"取消谱表限制|不限谱表", clause):
                changes["staff"] = 0
            if re.search(r"取消翻页限制|不限休止", clause):
                changes["rest"] = 0
            if re.search(r"(至少|不少于|最低|不低于)\s*\d+\s*页|超过\s*\d+\s*页以上|不要放宽|不要改|十|负|[-−]\s*\d|[.]\d+\s*页", clause):
                raise ValueError("请用数字控件确认页数上限和最低要求")
            if re.search(r"(最多|至多|超过|小于|低于|以下|上限|不高于|不大于)\s*[\d.]+\s*(mm|毫米|秒|s)|[\d.]+\s*(mm|毫米|秒|s)\s*(以下|以内)", clause.replace("不低于", "至少")):
                raise ValueError("谱表高度和翻页休止仅支持最低要求，请确认方向")
            if len(re.findall(r"\d+\s*页", clause)) > 1 or re.search(r"不要省纸|不要大谱表|不要翻页优先|如果|或者", clause):
                raise ValueError("有多个可能的选择，请分轮确认偏好")
            pages = re.search(r"(\d+)\s*页", clause)
            if pages:
                limit = int(pages[1])
                if not limit or re.search(r"第\s*\d+\s*页", clause):
                    raise ValueError("请区分页码和总页数上限")
                if "尽量" in clause or "最好" in clause:
                    changes["preferred_pages"] = limit
                else:
                    changes.update(pages=limit, preferred_pages=0, fallback_pages=0)
            for field, unit in (("staff", "mm|毫米"), ("rest", "秒|s")):
                match = re.search(rf"(\d+(?:\.\d+)?)\s*(?:{unit})", clause)
                if match:
                    value = float(match[1])
                    if value <= 0 or round(value, 2) != value:
                        raise ValueError("请输入正数，最多两位小数。取消要求请使用数值控件")
                    if "最好" in clause or "尽量" in clause or "期望" in clause:
                        field = "preferred_" + field
                    changes[field] = value
            for label, pattern in (("省纸", "省纸|页数优先|最少页|尽量少页"),
                                   ("大谱表", "大谱表|谱表优先|放大谱表|谱表越大越好"),
                                   ("翻页", "翻页优先|休止优先"), ("均衡", "均衡|折中")):
                if re.search(pattern, clause):
                    changes["secondary" if "其次" in clause else "priority"] = label
            if before == changes:
                raise ValueError(f"请确认“{clause}”对应的排版要求")
        return replace(self, **changes)


def revokes_extra(text):
    return bool(re.fullmatch(r"(?:撤销|取消|收回|禁止|不再允许|不允许|不要再)(?:备用页数|加页|增加页数|多一页)(?:授权|许可)?[。 ]*", text.strip()))


def resolve(rows, pref, *, complete):
    choices = select(rows, pref)
    if choices or not pref.fallback_pages:
        return choices, ""
    if not 0 < pref.pages < pref.fallback_pages:
        return [], "备用页数须大于原页数上限"
    if not complete:
        return [], "试排证据不完整，未启用备用页数"
    if pref.rest or "翻页" in (pref.priority, pref.secondary):
        if any(1 < r["pages"] <= pref.pages and r["staff_mm"] >= pref.staff and r["rest"] is None for r in rows):
            return [], "原页数内有未知翻页休止，未启用备用页数"
    choices = select(rows, replace(pref, pages=pref.fallback_pages))
    return choices, (f"本轮 {pref.pages} 页内无匹配，已启用 {pref.fallback_pages} 页授权" if choices else "")


def select(rows, pref):
    require_turns = pref.rest or "翻页" in (pref.priority, pref.secondary)
    eligible = []
    for row in rows:
        if pref.pages and row["pages"] > pref.pages or row["staff_mm"] < pref.staff:
            continue
        if row["pages"] > 1 and require_turns:
            if row["rest"] is None or row["rest"] < pref.rest:
                continue
        eligible.append(row)

    def objectives(row):
        axes = (-row["pages"], row["staff_mm"])
        if require_turns or pref.preferred_rest:
            rest = row["rest"] if row["rest"] is not None else -1
            axes += (float("inf") if row["pages"] == 1 else rest,)
        return axes

    unique = {}
    for row in eligible:
        unique.setdefault(objectives(row), row)
    front = [row for key, row in unique.items()
             if not any(other != key and all(a >= b for a, b in zip(other, key)) for other in unique)]

    def rank(row):
        excess = max(0, row["pages"] - pref.preferred_pages) if pref.preferred_pages else 0
        axes = objectives(row)
        if pref.preferred_staff or pref.preferred_rest or pref.secondary != "无":
            rest = axes[2] if len(axes) > 2 else 0
            penalties = (max(0, pref.preferred_staff - row["staff_mm"]),
                         max(0, pref.preferred_rest - rest) if pref.preferred_rest else 0)
            order = {"省纸": row["pages"], "大谱表": -row["staff_mm"], "翻页": -rest,
                     "均衡": row["pages"] - 2 * row["staff_mm"], "无": 0}
            return (excess, *penalties, order[pref.priority], order[pref.secondary],
                    row["pages"], -row["staff_mm"])
        if pref.priority == "翻页":
            return excess, -axes[2], row["pages"], -row["staff_mm"]
        if pref.priority == "大谱表":
            return excess, -row["staff_mm"], row["pages"]
        if pref.priority == "均衡":
            return excess, row["pages"] - 2 * row["staff_mm"], row["pages"]
        return excess, row["pages"], -row["staff_mm"]

    return sorted(front, key=rank)


def explain_conflict(rows, pref):
    hints = []
    for field, key, label, unit in (("pages", "pages", "页数上限", "页"),
                                    ("staff", "staff_mm", "最低谱表高度", " mm"),
                                    ("rest", "rest", "休止门槛", "秒")):
        if not getattr(pref, field):
            continue
        options = select(rows, replace(pref, **{field: 0}))
        values = [r[key] for r in options if r[key] is not None]
        if values:
            value = min(values) if field == "pages" else int(max(values) * 100) / 100
            hints.append(f"{label}改为 {value:g}{unit}")
    if (pref.rest or pref.priority == "翻页") and any(
            r["pages"] > 1 and r["rest"] is None for r in rows):
        hints.append("部分页界休止未知，需人工核对")
    return "当前候选没有可核实的匹配方案。" + ("；".join(hints) or "请确认可放宽的条件")

