"""Compile single-field history requests without exposing an answer ID to a model."""
from dataclasses import dataclass
import re

from .layout_task import names


FIELDS = {"pages": r"页数|总页|纸张数量", "staff": r"谱表|五线谱", "rest": r"休止"}
LEVEL = r"(?:上|往上|向上|回溯|上溯)([一二两三四五六七八九]|\d+)(?:级|代|层)"
PARENT = r"父版(?:本)?|父稿"
ROOT = r"最早(?:的)?(?:来源|出处|源头)|原始(?:的)?(?:来源|出处)|追溯到源头|最初(?:的)?来源"
RELATION = re.compile(rf"{PARENT}|{LEVEL}|来源|出处|源头|祖先|祖版|上溯|回溯|上[零〇一二两三四五六七八九十几\d]*[级代层]|上一版")


@dataclass(frozen=True)
class Relation:
    anchor: str
    kind: str
    depth: int
    field: str | None

    def context(self, text):
        # No other versions, preferences, permissions or paths leave the device.
        return dict(request=text, route="relation", anchor=self.anchor, relation=self.kind,
                    depth=self.depth, fields=[self.field] if self.field else list(FIELDS))


def relation_request(text, refs):
    if not RELATION.search(text):
        return None
    ids = set(re.findall(r"#(\d+)", text))
    matches = {r["event"] for r in refs if any(label in text for label in names(r))}
    anchors = ids | matches
    if len(anchors) != 1 or not anchors <= {r["event"] for r in refs}:
        raise ValueError("请指定一个唯一的起始版本编号，例如 #12")
    if re.search(r"授权|加页|备用页|放宽|允许|排不下|如果|否则|不要|不取|不用|不想|别用|取消|优先|恢复|页界|分页|同时|再改|另外|还是|或者|能否|是否|[?？]", text):
        raise ValueError("请单独指定要继承的字段和来源关系")
    fields = [k for k, pattern in FIELDS.items() if re.search(pattern, text)]
    if len(fields) > 1:
        raise ValueError("请一次只继承一个历史字段")
    chain = re.findall(PARENT, text)
    levels = re.findall(LEVEL, text)
    origin = re.findall(ROOT, text)
    if bool(chain) + len(levels) + len(origin) != 1:
        raise ValueError("请明确父版层数或指定字段的最早来源")
    if chain and len(chain) > 1 and "的".join(chain) not in text:
        raise ValueError("请明确父版层数")
    rest = re.sub(rf"{ROOT}|{LEVEL}|{PARENT}|#\d+", "", text)
    if RELATION.search(rest) or re.search(r"\d|[一二两三四五六七八九十]页", rest):
        raise ValueError("请分开指定来源关系和数值条件")
    depth = len(chain)
    if levels:
        token = levels[0].translate(str.maketrans("一二两三四五六七八九", "1223456789"))
        depth = int(token)
        if depth < 1:
            raise ValueError("父版层数必须是正整数")
    if not re.search(r"取|用|照|按|继承|跟|套|采用|参考|改成|换成", text):
        raise ValueError("请明确要继承的字段，查看来源可输入“查看#编号来源”")
    return Relation(next(iter(anchors)), "origin" if origin else "parent", depth,
                    fields[0] if fields else None)


def resolve_relation(request, field, lookup):
    """Walk only the named relation. lookup is scoped to one part and checks each PDF."""
    if not isinstance(field, str) or field not in FIELDS or (request.field and field != request.field):
        raise ValueError("不能修改该字段")
    if type(request.depth) is not int or (request.kind == "parent" and request.depth <= 0) or (
            request.kind == "origin" and request.depth != 0):
        raise ValueError("来源关系层数无效")
    from .execution import walk
    def successor(ref):
        if request.kind == "parent":
            return ref.get("parent")
        if request.kind == "origin":
            return ref["origins"].get(field)
        raise ValueError("未知来源关系")

    path = []
    value = None
    for event, ref in walk(request.anchor, lookup, successor):
        if ref.get("event") != event:
            raise ValueError("历史版本与起始声部不一致")
        path.append(event)
        if request.kind == "parent":
            if len(path) == request.depth + 1:
                return tuple(path), ref
        elif request.kind == "origin":
            current = ref["preferences"].get(field)
            if type(current) not in (int, float) or current <= 0 or value is not None and current != value:
                raise ValueError("历史字段来源链中的值缺失或不一致")
            value = current
            if "origins" not in ref:
                raise ValueError("缺少字段来源记录")
            if field not in ref["origins"]:
                return tuple(path), ref
    raise ValueError("缺少对应层级的父版记录")


def state_order(text, state):
    """Evaluate explicit state-dependent sorting locally. Never grant extra pages."""
    text = re.sub(r"^(?:(?:这|下)(?:一)?(?:次|轮|份|稿)(?:调整|试排|分谱)?)[，,]", "", text).rstrip("。")
    if re.fullmatch(r"(?:把|将)?(?:当前)?(?:首选和次选|主次)(?:的)?(?:排版)?(?:优先)?(?:目标)?(?:对调|互换|交换)(?:[，,]其他约束都保留)?", text):
        if state.goal.secondary == "无" or state.goal.priority == "均衡":
            raise ValueError("请先明确两个可交换的排序目标")
        return dict(priority=state.goal.secondary, secondary=state.goal.priority)
    match = re.fullmatch(r"(?:只改首选目标[，,])?(?:有效的加页许可仍在|有加页授权|加页授权有效)就优先(大谱表|省纸|翻页|均衡)[，,]否则优先(大谱表|省纸|翻页|均衡)", text)
    if match:
        grant = state.grant
        active = grant and (grant.cap, grant.limit) == (state.goal.pages, state.goal.fallback_pages)
        return dict(priority=match[1] if active else match[2])
    return None

