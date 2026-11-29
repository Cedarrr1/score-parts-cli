"""Offline, read-only investigation of one finding on an engraved PDF."""
from __future__ import annotations

import hashlib
import io
import json
import re
from fractions import Fraction
from pathlib import Path
from xml.etree import ElementTree as ET

from lxml import etree
from PIL import Image, ImageChops
from pypdf import PdfReader
from reportlab.graphics import renderPDF
from reportlab.pdfgen import canvas
from svglib.svglib import svg2rlg

from .engine import _load_engraving, _read_musicxml, _single_part, _verovio_resources
from .quality import render_page_png, svg_measure_visibility


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def region(value):
    if (isinstance(value, (tuple, list)) and len(value) == 4
            and all(type(x) in (int, float) for x in value)
            and 0 <= value[0] < value[2] <= 1 and 0 <= value[1] < value[3] <= 1):
        return list(value)
    return None


def page_binding(batch, score, part, page):
    pdf = (batch / part["file"]).resolve()
    if not pdf.is_relative_to(batch.resolve()):
        raise ValueError("PDF 路径超出当前批次")
    return dict(batch=batch.name, source_sha256=score.get("source_sha256"), part_id=part["id"],
                file=part["file"], pdf_sha256=digest(pdf), page=page,
                template=part.get("template", "旧版"), template_version=part.get("template_version"))


def _picture(pdf, page):
    return Image.open(io.BytesIO(render_page_png(pdf, page, width=1786))).convert("RGB")


def _probe(svg, matrix, size):
    # Use the exact placement matrix written by the exporter, including old fit-to-page layouts.
    drawing = svg2rlg(io.BytesIO(svg))
    stream = io.BytesIO()
    paper = canvas.Canvas(stream, pagesize=size)
    paper.transform(*matrix)
    renderPDF.draw(drawing, paper, 0, 0)
    paper.save()
    return _picture(stream.getvalue(), 1)


def _music_matrix(page):
    content = page.get_contents().get_data()
    match = re.match(rb'\s*q\s+1 0 0 1 0 0 cm\s+BT /\S+ [\d.]+ Tf [\d.]+ TL ET\s+([-\d. ]+) cm', content)
    if match:
        matrix = tuple(map(float, match[1].split()))
        if len(matrix) == 6:
            return matrix
    raise ValueError("无法验证此 PDF 的渲染坐标变换")


def _tag(node, fallback):
    if not node.get("id"):
        node.set("id", fallback)
    return node.get("id")


def _crop(image, box):
    return image.crop(tuple(round(n * size) for n, size in zip(box, image.size * 2)))


def _union(boxes):
    return [min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes)]


def _padded(box):
    return [max(0, box[0] - .02), max(0, box[1] - .025),
            min(1, box[2] + .02), min(1, box[3] + .025)]


def _intersects(first, second):
    return all(first[i] < second[i+2] and second[i] < first[i+2] for i in (0, 1))


def _locator(root, by_id, matrix, size, index=None):
    systems = root.xpath('//*[@class="system"]')
    system_ids = {system: i for i, system in enumerate(systems, 1)}
    markers = []
    for group in root.xpath('//*[@class="measure"]'):
        ordinal = by_id.get(group.get("id"))
        if ordinal is None or (index and ordinal != index):
            continue
        system = next((parent for parent in group.iterancestors() if parent in system_ids), None)
        for staff_no, staff in enumerate(group.xpath('.//*[@class="staff"]'), 1):
            lines = staff.xpath('./*[local-name()="path"]/@d')
            coords = [tuple(map(float, m.groups())) for line in lines if
                      (m := re.fullmatch(r'M([-\d.]+) ([-\d.]+) L([-\d.]+) ([-\d.]+)', line))]
            if not coords:
                continue
            x0, y0 = min(v[0] for v in coords), min(v[1] for v in coords)
            x1, y1 = max(v[2] for v in coords), max(v[3] for v in coords)
            color = 0xE00000 + len(markers)
            # Staff paths give a location even if Verovio hides the staff glyphs.
            mark = etree.SubElement(group, "{http://www.w3.org/2000/svg}rect",
                                    x=str(x0), y=str(y0-90), width=str(x1-x0), height=str(y1-y0+180),
                                    fill=f"#{color:06x}", stroke="none")
            markers.append((ordinal, system_ids.get(system), staff_no, group, mark, color))
    if not markers:
        return []
    locator = _probe(etree.tostring(root), matrix, size)
    candidates = {}
    for ordinal, system, staff, group, mark, color in markers:
        group.remove(mark)
        rgb = tuple(color.to_bytes(3, "big"))
        delta = ImageChops.difference(locator, Image.new("RGB", locator.size, rgb))
        r, g, b = delta.split()
        bounds = ImageChops.lighter(ImageChops.lighter(r, g), b).point(
            lambda x: 255 if x == 0 else 0).getbbox()
        if bounds:
            box = [n / length for n, length in zip(bounds, locator.size * 2)]
            entry = candidates.setdefault(ordinal, (ordinal, group, system, []))
            entry[3].append(dict(staff=staff, region=box))
    return list(candidates.values())


def _music_body(proof, actual, size):
    bounds = ImageChops.invert(proof.getchannel("G")).getbbox()
    top = max(round(50 * actual.height / size[1]), bounds[1] if bounds else 0)
    return (0, top, actual.width, actual.height)


def _verify_location(root, matrix, size, actual):
    proof = _probe(etree.tostring(root), matrix, size)
    body = _music_body(proof, actual, size)
    delta = ImageChops.difference(proof.getchannel("G"), actual.getchannel("G"))
    if delta.crop(body).getbbox() is not None:
        raise ValueError("重放谱面与最终 PDF 像素不一致")


def _scope(records, measures, position=None):
    items = []
    for ordinal, _, system, staves in records:
        box = _union([staff["region"] for staff in staves])
        if position and not _intersects(box, position):
            continue
        items.append(dict(measure_index=ordinal, measure_number=measures[ordinal-1].get("number"),
                          system=system, region=box, staves=staves,
                          overlapping_staves=[staff["staff"] for staff in staves
                                               if position and _intersects(staff["region"], position)]))
    return items


def _boundary_music(measures, left, right):
    end, start = measures[left-1], measures[right-1]
    information = []
    for measure in (end, start):
        notes = measure.findall("note")
        information.append(dict(number=measure.get("number"), pitched=sum(n.find("pitch") is not None for n in notes),
                                rests=sum(n.find("rest") is not None for n in notes),
                                ties=sum(n.find("tie") is not None or n.find("notations/tied") is not None for n in notes),
                                words=[n.text for n in measure.findall("direction/direction-type/words") if n.text]))
    history = measures[:right]
    tempi = [n.get("tempo") for m in history for n in m.findall(".//sound") if n.get("tempo")]
    result = dict(boundary_measures=information, last_encoded_quarter_bpm=tempi[-1] if tempi else None,
                  rest_seconds=None)
    if right != left + 1:
        return dict(result, timing_reason="页间源小节不连续，需核对合并休止或跳转。")
    if not tempi:
        return dict(result, timing_reason="本声部在页间没有明确的速度数据。")
    # Only estimate explicitly notated rests on a simple continuous playback path.
    if (any(m.findall(".//repeat") or any(
            set(n.attrib) & {"dacapo", "dalsegno", "tocoda", "fine", "segno", "coda", "forward-repeat", "time-only"}
            for n in m.findall(".//sound")) for m in measures)
            or any(m.find(".//sound[@tempo]") is not None or m.findall(".//metronome")
                   or m.findall(".//fermata") for m in (end, start))):
        return dict(result, timing_reason="需先确认反复、跳转或交界小节的速度变化。")
    if any(m.findall("backup") or m.findall("forward") or m.findall(".//tie")
           or m.findall(".//tied") or m.findall("attributes/measure-style/multiple-rest")
           or len({n.findtext("voice", "1") for n in m.findall("note")}) != 1 for m in (end, start)):
        return dict(result, timing_reason="交界小节含多声部、延音、时值跳转或合并休止，需手动判断。")
    try:
        duration = Fraction(0)
        for ordinal, measure, at_end in ((left, end, True), (right, start, False)):
            divisions = [n.text for m in measures[:ordinal] for n in m.findall("attributes/divisions")]
            if not divisions or len(measure.findall("attributes/divisions")) > 1:
                raise ValueError
            notes = measure.findall("note")
            for note in reversed(notes) if at_end else notes:
                if note.find("rest") is None:
                    break
                if note.find("duration") is None:
                    raise ValueError
                duration += Fraction(note.findtext("duration")) / Fraction(divisions[-1])
        seconds = 60 * duration / Fraction(tempi[-1])
        if seconds < 0:
            raise ValueError
    except (ValueError, ZeroDivisionError, TypeError):
        return dict(result, timing_reason="交界小节的速度或时值数据不完整。")
    return dict(result, rest_seconds=round(float(seconds), 2),
                timing_reason="按源谱连续显式休止与四分音符速度估算。")


def _measure_timeline(measure, divisions):
    """Return (length_quarters, sounding_intervals) for one measure, across all staves."""
    cursor = 0
    last_start = 0
    intervals = []
    length_units = 0
    for child in measure:
        if child.tag == "attributes":
            value = child.findtext("divisions")
            if value:
                divisions = int(value)
        elif child.tag == "backup":
            cursor -= int(child.findtext("duration") or 0)
        elif child.tag == "forward":
            cursor += int(child.findtext("duration") or 0)
            length_units = max(length_units, cursor)
        elif child.tag == "note":
            if child.find("grace") is not None:
                continue
            duration = child.findtext("duration")
            if not duration:
                continue
            value = int(duration)
            if child.find("chord") is not None:
                start = last_start
            else:
                start = cursor
                cursor += value
                last_start = start
            length_units = max(length_units, start + value)
            if child.find("rest") is None:
                intervals.append((start, start + value, child.findtext("staff", "1")))
    nominal = None
    if divisions:
        for child in measure.findall("attributes"):
            beats, beat_type = child.findtext("time/beats"), child.findtext("time/beat-type")
            if beats and beat_type:
                try:
                    nominal = float(beats) * 4 / float(beat_type)
                except (ValueError, ZeroDivisionError):
                    nominal = None
    length = nominal if nominal else (length_units / divisions if divisions else None)
    return length, intervals, divisions


def _common_rest(measures, left, right, *, fallback_tempo=None):
    """Estimate the page-turn silence at a barline across all staves/voices.

    The gap is (trailing silence in the last measure) + (leading silence in the
    first measure of the next page), measured between the last sounding note on
    the page and the first sounding note after it.  This handles two-staff and
    multi-voice parts: if any staff is still sounding at the boundary, the gap
    shrinks or disappears.
    """
    result = {"rest_seconds": None, "timing_reason": None,
              "basis": {"last_sounding_staffs": [], "first_sounding_staffs": []}}
    if not (1 <= left < right <= len(measures)) or right != left + 1:
        return dict(result, timing_reason="页间源小节不连续，需核对合并休止或跳转。")
    history = measures[:right]
    tempi = [node.get("tempo") for measure in history for node in measure.findall(".//sound")
             if node.get("tempo")]
    tempo_source = "本声部"
    if not tempi and fallback_tempo:
        tempi = [str(fallback_tempo)]
        tempo_source = "同一总谱其他声部"
    if not tempi:
        return dict(result, timing_reason="本声部在页间没有明确的速度数据。")
    end, start = measures[left - 1], measures[right - 1]
    if any(measure.findall(".//repeat") or any(
            set(node.attrib) & {"dacapo", "dalsegno", "tocoda", "fine", "segno", "coda",
                                "forward-repeat", "time-only"}
            for node in measure.findall(".//sound")) for measure in measures):
        return dict(result, timing_reason="需先确认反复、跳转或交界小节的速度变化。")
    if any(measure.find(".//sound[@tempo]") is not None or measure.findall(".//metronome")
           or measure.findall(".//fermata") for measure in (end, start)):
        return dict(result, timing_reason="需先确认反复、跳转或交界小节的速度变化。")
    try:
        tempo = Fraction(tempi[-1])
        divisions = None
        for measure in measures[:left]:
            value = measure.findtext("attributes/divisions")
            if value:
                divisions = int(value)
        if not divisions:
            return dict(result, timing_reason="交界小节的速度或时值数据不完整。")
        end_length, end_notes, d1 = _measure_timeline(end, divisions)
        start_length, start_notes, _ = _measure_timeline(start, divisions)
        if not end_length or not start_length:
            return dict(result, timing_reason="交界小节的速度或时值数据不完整。")
        last_end = max((note[1] for note in end_notes), default=0) / divisions
        first_start = min((note[0] for note in start_notes), default=start_length * divisions) / divisions
        tail = max(0.0, end_length - last_end)
        head = max(0.0, first_start)
        seconds = 60 * (tail + head) / float(tempo)
    except (ValueError, ZeroDivisionError, TypeError):
        return dict(result, timing_reason="交界小节的速度或时值数据不完整。")
    last_staffs = sorted({note[2] for note in end_notes if note[1] == max(n[1] for n in end_notes)})
    first_staffs = sorted({note[2] for note in start_notes if note[0] == min(n[0] for n in start_notes)})
    basis = {"tail_quarters": round(tail, 3), "head_quarters": round(head, 3),
             "last_sounding_staffs": last_staffs if end_notes else [],
             "first_sounding_staffs": first_staffs if start_notes else [],
             "staffs": sorted({note[2] for note in end_notes + start_notes})}
    if seconds <= 0:
        return dict(result, rest_seconds=0.0, basis=basis,
                    timing_reason="交界处仍有声部在发声，未形成共同休止。")
    return dict(result, rest_seconds=round(float(seconds), 2), basis=basis,
                timing_reason=(f"所有声部在交界处共同休止：尾部 "
                               f"{round(tail, 2)} 拍 + 起始 {round(head, 2)} 拍，"
                               f"四分音符 {tempi[-1]} BPM（速度取自{tempo_source}）。"))


def _turn_context(next_svg, reader, pdf, page, root, actual, matrix, size,
                  by_id, measures, directory):
    next_page = reader.pages[page]
    next_size = tuple(map(float, (next_page.mediabox.width, next_page.mediabox.height)))
    contexts = ((page, root, actual, matrix, size, "last-system.png", True),
                (page+1, etree.fromstring(next_svg.encode()),
                 _picture(pdf, page+1), _music_matrix(next_page), next_size, "next-system.png", False))
    pages = []
    for number, tree, image, transform, paper, file, last in contexts:
        _verify_location(tree, transform, paper, image)
        candidates = [m for m in _scope(_locator(tree, by_id, transform, paper), measures)
                      if m["system"] is not None]
        if not candidates:
            raise ValueError(f"第 {number} 页找不到可验证的谱行")
        systems = [m["system"] for m in candidates]
        target = max(systems) if last else min(systems)
        selected = [m for m in candidates if m["system"] == target]
        bounds = _padded(_union([m["region"] for m in selected]))
        _crop(image, bounds).save(directory / file)
        pages.append(dict(page=number, file=file, region=bounds, measures=selected))
    left = pages[0]["measures"][-1]["measure_index"]
    right = pages[1]["measures"][0]["measure_index"]
    return dict(type="page_turn", pages=pages, last_page=False,
                **_boundary_music(measures, left, right))


def _inspect(source, pdf, part, issue, report, directory, legacy):
    index = issue.get("measure_index")
    page = report["binding"]["page"]
    actual = _picture(pdf, page)
    if region(issue.get("region")):
        _crop(actual, issue["region"]).save(directory / "final.png")
        report["region"] = issue["region"]
    reader = PdfReader(pdf)
    turn = issue.get("code") == "page_turn_review"
    if turn and page == len(reader.pages):
        report.update(context=dict(type="page_turn", pages=[], last_page=True),
                      reason="该页是本份分谱末页，后面没有需要翻阅的谱页。")
        return
    if not source or not source.is_file():
        raise ValueError("缺少对应源谱")
    source_hash = digest(source)
    expected = report["binding"]["source_sha256"]
    if expected and expected != source_hash:
        raise ValueError("源谱摘要与批次不一致")
    report["binding"]["source_sha256"] = source_hash
    xml = ET.fromstring(_single_part(_read_musicxml(source), part["id"]))
    measures = xml.findall("./part/measure")
    source_measures = [ET.tostring(m, encoding="utf-8") for m in measures]
    by_id = {_tag(m, f"sp-measure-{i}"): i for i, m in enumerate(measures, 1)}
    if len(by_id) != len(measures):
        raise ValueError("小节标识重复")
    position = region(issue.get("region"))
    if not index and not position and not turn:
        raise ValueError("提示缺少可验证的小节或页内位置")
    if index and not 1 <= index <= len(measures):
        raise ValueError("小节序号超出源声部范围")
    for mi, m in enumerate(measures, 1):
        for ni, note in enumerate(m.findall("note")):
            _tag(note, f"sp-event-{mi}-{ni}")
    with _verovio_resources() as resources:
        toolkit, _ = _load_engraving(ET.tostring(xml), part["name"], resources,
                                     part.get("scale", 70), part.get("margin_mm", 12),
                                     preserve_staff_hiding=legacy, layout=part.get("layout"))
        original = toolkit.renderToSVG(page)
        if turn:
            if toolkit.getPageCount() != len(reader.pages):
                raise ValueError("重放页数与最终 PDF 不一致")
            next_svg = toolkit.renderToSVG(page+1)
    pdf_page = reader.pages[page - 1]
    size = tuple(map(float, (pdf_page.mediabox.width, pdf_page.mediabox.height)))
    matrix = _music_matrix(pdf_page)
    # Render a locator overlay in the same SVG coordinate system. Direct staff lines
    # also exist on hidden staves where the rendered group has empty visual bounds.
    root = etree.fromstring(original.encode())
    if turn:
        context = _turn_context(next_svg, reader, pdf, page, root, actual, matrix, size,
                                by_id, measures, directory)
        report.update(context=context, reason=(
            "已提取翻页前后谱行。请结合演奏速度及装订判断。"))
        report["steps"].append(dict(tool="inspect_page_boundary", pages=[page, page+1]))
        return
    located = _locator(root, by_id, matrix, size, index)
    scoped = _scope(located, measures, None if index else position)
    if len(scoped) != 1:
        if issue.get("code") != "measure_visibility" or index:
            raise ValueError("该区域无法唯一对应一个源小节")
        _verify_location(root, matrix, size, actual)
        for item in scoped:
            file = f"measure-{item['measure_index']}.png"
            _crop(actual, _padded(item["region"])).save(directory / file)
            item["file"] = file
        report["context"] = dict(type="visibility_range", page=page, measures=scoped)
        report["reason"] = ("框内有多个候选小节，请选一个继续核查。" if scoped
                            else "框与可映射的源小节没有交集，请查看原框与谱面。")
        report["steps"].append(dict(tool="locate_overlapping_measures", candidates=len(scoped)))
        return
    ordinal = scoped[0]["measure_index"]
    group = next(record[1] for record in located if record[0] == ordinal)
    box = scoped[0]["region"]
    measure = measures[ordinal-1]
    notes = [n for n in measure.findall("note") if n.get("print-object") != "no"]
    report.update(measure_index=ordinal, measure_number=measure.get("number"))
    (directory / "source.xml").write_bytes(source_measures[ordinal-1])
    report["steps"].append(dict(tool="read_source_measure", events=len(notes), file="source.xml"))
    # Assign diagnostic IDs to source events and propagate them through MusicXML import.
    # Preserve any existing IDs, including references from ties or other notation.
    events = {}
    for i, note in enumerate(notes):
        key = _tag(note, f"sp-event-{ordinal}-{i}")
        if key in events or i >= 1024:
            raise ValueError("无法唯一标识小节事件")
        events[key] = dict(source_staff=note.findtext("staff","1"),
                           kind="rest" if note.find("rest") is not None else "note",
                           color=(64 + (i % 32)*5, 0, 64 + (i//32)*5))
    (directory / "render.svg").write_bytes(etree.tostring(group))
    staves = group.xpath('.//*[@class="staff"]')
    heads = {}
    for staff_no, staff in enumerate(staves, 1):
        for node in staff.iter():
            event = events.get(node.get("id"))
            if event is not None:
                refs = node.xpath('./*[@class="notehead"]/*[local-name()="use"]')
                if refs and not node.xpath('ancestor-or-self::*[@visibility="hidden" or @display="none"]') and not node.xpath('ancestor-or-self::*[@transform and ancestor::*[@class="measure"]]'):
                    heads[node.get("id")] = (staff_no, tuple((r.get("{http://www.w3.org/1999/xlink}href"),
                                               r.get("transform")) for r in refs))
                event["render_staff"] = staff_no
                event["svg_class"] = node.get("class")
                color = "#%02x%02x%02x" % event["color"]
                node.set("fill", color)
                node.set("color", color)
    visibility = svg_measure_visibility(etree.tostring(group), page)[0][1]
    report["steps"].append(dict(tool="inspect_svg", file="render.svg", visibility=visibility))
    proof = _probe(etree.tostring(root), matrix, size)
    # Header is a separate PDF overlay. Compare the complete music area including whitespace.
    body = _music_body(proof, actual, size)
    equal = ImageChops.difference(proof.getchannel("G"),actual.getchannel("G")).crop(body).getbbox() is None
    report["steps"].append(dict(tool="compare_pdf_pixels", width=actual.width,
                                body_px=body, green_channel_identical=equal))
    erased_match = False
    if not equal and events and all(e.get("render_staff") for e in events.values()):
        for node in group.iter():
            if node.get("id") in events:
                node.set("display", "none")
        erased = _probe(etree.tostring(root), matrix, size)
        erased_match = ImageChops.difference(erased.getchannel("G"), actual.getchannel("G")).crop(body).getbbox() is None
        report["steps"].append(dict(tool="compare_without_source_events", green_channel_identical=erased_match))
    if not equal and not erased_match:
        raise ValueError("重放谱面与最终 PDF 像素不一致")
    if box[1] * actual.height < body[1]:
        raise ValueError("小节超出已验证谱面")
    report["region"] = box
    _crop(actual,box).save(directory / "final.png")
    _crop(proof,box).save(directory / "proof.png")
    # Restrict event attribution horizontally to this measure, allowing ledger lines
    # above and below the staff. Each tagged glyph has a distinct non-black color.
    band = _crop(proof,[box[0],max(0,box[1]-.025),box[2],min(1,box[3]+.025)])
    counts = {color:n for n,color in band.getcolors(band.width*band.height)}
    for event in events.values():
        event["solid_pixels"] = counts.get(event["color"],0)
    # MusicXML voices can engrave coincident noteheads. Require identical glyph and
    # transform on the same staff and an independently painted partner.
    for key, head in heads.items():
        if not events[key]["solid_pixels"]:
            for partner, other_head in heads.items():
                if head == other_head and events[partner]["solid_pixels"]:
                    events[key]["shared_notehead_with"] = partner
                    break
    report["events"] = events
    report["steps"].append(dict(tool="inspect_final_crop", file="final.png", proof="proof.png"))
    if issue.get("code") != "measure_visibility" or not events:
        return
    if erased_match and any(e["solid_pixels"] for e in events.values()):
        report.update(verdict="已证实", reason="保留源事件时谱面有差异，移除本小节这些符号后才与最终 PDF 完全吻合。")
    elif (len(staves)==1 and visibility[0] and not any(visibility[0])
            and all(e.get("render_staff")==1 and not e["solid_pixels"] for e in events.values())):
        report.update(verdict="已证实", reason="源小节有可打印事件，SVG 单谱表全部隐藏，最终 PDF 对应位置缺少这些符号。")
    elif equal and all(e.get("render_staff") and (e["solid_pixels"] or e.get("shared_notehead_with")) for e in events.values()):
        lower = [e for e in events.values() if e["source_staff"]=="2"]
        cross = sum(str(e["render_staff"]) != e["source_staff"] for e in events.values())
        report.update(verdict="证据支持正常", reason=f"源谱 {len(events)} 个可打印事件均有对应符号像素。下谱表有 {len(lower)} 个事件，{cross} 个事件由另一谱表的 SVG 组承载。")


def investigate(batch, score, part, issue, source, *, output=None, legacy=None):
    import tempfile
    page = issue.get("page")
    if not page:
        raise ValueError("这条提示没有页码")
    binding = page_binding(batch, score, part, page)
    base = output or batch / "investigations"
    base.mkdir(parents=True, exist_ok=True)
    directory = Path(tempfile.mkdtemp(prefix=f"p{page}-",dir=base))
    report = dict(binding=binding, finding=issue, verdict="待谱务判断",
                  reason="需要谱务人员结合局部图像判断该提示。", steps=[],
                  replay=dict(source=str(source.resolve()) if source else None, batch=str(batch.resolve()),
                              bound_source_sha256=binding["source_sha256"],
                              pdf=str((batch / part["file"]).resolve()), part=part["id"],
                              scale=part.get("scale",70), margin_mm=part.get("margin_mm",12),
                              legacy=legacy, layout=part.get("layout")))
    try:
        if issue.get("binding") and issue["binding"] != binding:
            raise ValueError("疑点属于另一份 PDF 或页码")
        try:
            _inspect(source, batch / part["file"], part, issue, report, directory, bool(legacy))
        except ValueError as error:
            if legacy is not None or str(error) != "重放谱面与最终 PDF 像素不一致":
                raise
            report["replay"]["legacy"] = True
            _inspect(source, batch / part["file"], part, issue, report, directory, True)
        if digest(batch / part["file"]) != binding["pdf_sha256"]:
            report.pop("region", None)
            report.pop("context", None)
            report["verdict"] = "待谱务判断"
            raise ValueError("调查期间 PDF 已更改")
    except (OSError, ValueError, RuntimeError, IndexError, StopIteration) as error:
        report["verdict"] = "待谱务判断"
        report["reason"] = str(error) or "渲染结构缺少对应元素"
    path = directory / "report.json"
    path.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf8")
    return path, report


def main():
    import argparse

    parser = argparse.ArgumentParser(description="在新目录重放本地调查报告")
    parser.add_argument("report", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    original = json.loads(args.report.read_text(encoding="utf8"))
    replay, binding = original["replay"], original["binding"]
    batch = Path(replay["batch"])
    if digest(batch / binding["file"]) != binding["pdf_sha256"]:
        parser.error("PDF 摘要已变化")
    source = Path(replay["source"]) if replay["source"] else None
    part = dict(id=binding["part_id"], name=binding["part_id"], file=binding["file"],
                scale=replay["scale"], margin_mm=replay["margin_mm"],
                template=binding["template"], template_version=binding["template_version"], layout=replay.get("layout"))
    score = dict(binding, source_sha256=replay.get("bound_source_sha256", binding["source_sha256"]))
    path, result = investigate(batch, score, part, original["finding"], source,
                               output=args.output, legacy=replay["legacy"])
    print(result["verdict"], path)


if __name__ == "__main__":
    main()
