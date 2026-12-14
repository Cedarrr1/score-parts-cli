"""Append-only task graph embedded in a batch score, partitioned by part."""
from copy import deepcopy
from datetime import datetime, timezone
from .investigation import digest


def record(score, batch, old, new, *, undo=False, candidates=(), parent_event=None, origins=None):
    if old["id"] != new["id"]:
        raise ValueError("不能跨声部采用历史版本")
    index = {r["event"]:r for r in references(score,old["id"])}
    if not parent_event and not undo and index:
        head=next(iter(index.values()))
        if head["candidate"]["file"]==old["file"]:
            parent_event=head["event"]
    if undo:
        restored = next((r for r in index.values() if r["candidate"]["file"]==new["file"]), None)
        parent_event = restored["event"] if restored else None
        origins = restored["origins"] if restored else {}
    origins = dict(origins or {})
    verify_dependencies(batch,index,origins,new.get("layout_preferences",{}),parent_event)
    graph = score.setdefault("task_graphs", {}).setdefault(old["id"], {"nodes": {}, "edges": []})
    nodes = graph["nodes"]

    def node(kind, **data):
        key = str(len(nodes) + 1)
        nodes[key] = dict(kind=kind, **deepcopy(data))
        return key

    def edge(source, relation, target):
        graph["edges"].append([source, relation, target])

    def candidate(part):
        fingerprint = digest(batch / part["file"])
        metrics = part.get("layout_metrics", {})
        if metrics.get("pdf_sha256", fingerprint) != fingerprint:
            raise ValueError("历史候选文件已变化")
        for key, item in nodes.items():
            if item["kind"] == "candidate" and item.get("file") == part["file"]:
                if item["sha"] != fingerprint:
                    raise ValueError("历史文件的内容与记录不符")
                return key
        key = node("candidate", file=part["file"], sha=fingerprint, pages=part["pages"],
                   staff=metrics.get("staff_mm"), layout=part.get("layout"), scale=part.get("scale"),
                   margin=part.get("margin_mm"), systems=metrics.get("pages"),
                   snapshot={k:v for k,v in part.items() if k not in ("previous_layout","preference_history")})
        edge(key, "verified_by", node("evidence", findings=part.get("findings", []),
                                      turns=metrics.get("turns", [])))
        return key

    before, after = candidate(old), candidate(new)
    event = node("undo" if undo else "adopt", time=datetime.now(timezone.utc).isoformat())
    edge(event, "from", before)
    edge(event, "restores" if undo else "accepts", after)
    if graph.get("head"):
        edge(event, "previous", graph["head"])
    if parent_event:
        edge(event,"parent",parent_event)
    for field, source in origins.items():
        edge(event,"inherits."+field,source)
    graph["head"] = event
    if not undo:
        base = next((t for s,r,t in graph["edges"] if s==parent_event and r in ("accepts","restores")),before)
        if not parent_event and index:
            base = before
        if after != base:
            edge(after, "derived_from", base)
        for change in new.get("preference_history", []):
            turn = node("turn", request=change["request"],bindings=change.get("bindings",{}),
                        operation=change.get("kind"), revision=change.get("revision"),
                        relation_path=change.get("relation_path", []),
                        focus=change.get("focus", 0), reflow=change.get("reflow", False),
                        grant=change.get("grant"),undo_field=change.get("undo_field"))
            edge(event, "includes", turn)
            edge(turn, "sets", node("state", preferences=change["preferences"]))
            sources = [*change.get("sources", []), change.get("restored_event")]
            for source in dict.fromkeys(sources):
                if source in nodes:
                    edge(turn, "recalls", source)
            ref = change.get("reference")
            if ref:
                match = next((r for r in candidates if r["part"]["layout_metrics"]["pdf_sha256"] == ref), None)
                if match:
                    key = after if ref == nodes[after]["sha"] else node(
                        "trial", sha=ref, pages=match["pages"], staff=match["staff_mm"], rest=match["rest"])
                    edge(turn, "references", key)
    edge(event, "state", node("state", preferences=new.get("layout_preferences", {})))


def versions(score, part_id):
    graph = score.get("task_graphs", {}).get(part_id, {})
    nodes = graph.get("nodes", {})
    links = {}
    for source, relation, target in graph.get("edges", []):
        links.setdefault(source, {})[relation] = target
    event = graph.get("head")
    visited = set()
    while event and event not in visited:
        visited.add(event)
        edges = links[event]
        part = nodes[edges.get("accepts") or edges["restores"]]
        label = "采用" if "accepts" in edges else "撤回"
        yield event, f"{label} · {part['pages']} 页 · {part['sha'][:8]}", nodes[edges["state"]]["preferences"]
        event = edges.get("previous")


def references(score, part_id):
    """Project version-scoped facts, keeping historical requests out of active constraints."""
    graph = score.get("task_graphs", {}).get(part_id, {})
    nodes = graph.get("nodes", {})
    outgoing = {}
    for s,r,t in graph.get("edges",[]):
        outgoing.setdefault(s,[]).append((r,t))
    for event, label, prefs in versions(score, part_id):
        links = [(r, nodes[t]) for r,t in outgoing[event]]
        parent = next((t for r,t in outgoing[event] if r=="parent"),None)
        origins = {r[9:]:t for r,t in outgoing[event] if r.startswith("inherits.")}
        part = next(n for r, n in links if r in ("accepts", "restores"))
        yield dict(event=event, label=label, preferences=prefs, candidate=part,
                   parent=parent,origins=origins,
                   time=nodes[event]["time"], requests=[n["request"] for r, n in links if r=="includes"])


def lineage(index, event, field=None):
    """Walk an explicit relationship only. Never substitute chronological history."""
    from .execution import walk
    def successor(ref):
        return ref.get("origins", {}).get(field) if field else ref.get("parent")
    return [key for key, _ in walk(event, index.get, successor)]


def verify_dependencies(batch,index,origins,preferences,parent=None):
    from .layout_preferences import Preferences
    required=set(lineage(index,parent))
    for field,event in origins.items():
        if field=="fallback_pages" or field not in Preferences.__dataclass_fields__ or not event:
            raise ValueError("不能继承该历史字段或授权")
        for source in lineage(index,event,field):
            values=index[source]["preferences"]
            if field not in values or values[field]!=preferences.get(field):
                raise ValueError("历史字段与当前约束不一致")
            required.add(source)
    for source in required:
        verify_file(batch,index[source])


def checked_reference(batch, score, part_id, event):
    ref = next((r for r in references(score, part_id) if r["event"] == event), None)
    if not ref:
        raise ValueError("历史版本不属于当前声部")
    return verify_file(batch,ref)


def verify_file(batch,ref):
    part = ref["candidate"]
    path = (batch / part["file"]).resolve()
    if not path.is_relative_to(batch.resolve()) or not path.is_file() or digest(path) != part["sha"]:
        raise ValueError("历史 PDF 已变化，请重新核实")
    return ref

