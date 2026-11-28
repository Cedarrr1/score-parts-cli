"""Local checks for generated PDF parts, using PDFium for raster review."""

from __future__ import annotations

import io
from pathlib import Path

import pypdfium2 as pdfium
from PIL import Image
from pypdf import PdfReader


A4_WIDTH_PT = 595.276
A4_HEIGHT_PT = 841.890


def finding(code: str, severity: str, message: str, *, page: int | None = None,
            evidence: str = "", source: str = "local") -> dict:
    return {
        "code": code, "severity": severity, "message": message,
        "page": page, "evidence": evidence, "source": source, "resolved": False,
    }


def _ink_bounds(page, width: int = 900, *, exclude_header: bool = False):
    page_width, _ = page.get_size()
    picture = page.render(scale=width / page_width).to_pil()
    mask = picture.convert("L").point(lambda value: 255 if value < 245 else 0)
    if exclude_header:
        mask.paste(0, (0, 0, picture.width, int(50 * width / page_width)))
    return mask.getbbox(), picture.size


def check_pdf(path: Path, title: str, instrument: str, expected_measures: int) -> dict:
    result = {"file": str(path), "pages": 0, "expected_measures": expected_measures,
              "paper": "A4", "findings": []}
    issues = result["findings"]
    if expected_measures < 1:
        issues.append(finding("no_measures", "error", "源声部没有小节"))
    try:
        reader = PdfReader(path)
        document = pdfium.PdfDocument(path)
    except Exception as error:
        issues.append(finding("invalid_pdf", "error", "PDF 无法打开", evidence=str(error)))
        return result
    try:
        result["pages"] = len(document)
        if not len(document):
            issues.append(finding("empty_pdf", "error", "PDF 没有页面"))
            return result
        if len(reader.pages) != len(document):
            issues.append(finding("page_count", "error", "PDF 页数读取结果不一致"))
        for index in range(len(document)):
            number = index + 1
            page = document[index]
            width_pt, height_pt = page.get_size()
            if abs(width_pt - A4_WIDTH_PT) > 1 or abs(height_pt - A4_HEIGHT_PT) > 1:
                issues.append(finding("paper_size", "error", "页面不是 A4", page=number,
                                      evidence=f"{width_pt:.1f} × {height_pt:.1f} pt"))
            bounds, image_size = _ink_bounds(page)
            music_bounds, _ = _ink_bounds(page, exclude_header=True)
            page.close()
            if music_bounds is None:
                issues.append(finding("blank_page", "error", "页面没有可见内容", page=number))
                continue
            if number == len(document):
                result["last_page_fill"] = music_bounds[3] / image_size[1]
            x0, y0, x1, y1 = bounds
            image_width, image_height = image_size
            previous = len(issues)
            if min(x0, y0, image_width - x1, image_height - y1) <= 2:
                issues.append(finding("edge_ink", "warning", "页面边缘有内容，检查是否裁切", page=number))
            elif min(x0, image_width - x1) < image_width * 0.025:
                issues.append(finding("tight_margin", "warning", "左右边距较窄，请检查打印效果", page=number))
            if number == len(document) and len(document) > 1 and y1 < image_height * 0.43:
                issues.append(finding("sparse_last_page", "review", "末页内容较少，可检查分页与翻页位置", page=number,
                                      evidence=f"最下方内容位于页面高度的 {y1 / image_height:.0%}"))
            if number < len(document) and y1 > image_height * 0.88:
                issues.append(finding("page_turn_review", "review", "本页谱面接近页底，请人工检查翻页是否方便", page=number,
                                      evidence=f"最下方内容位于页面高度的 {y1 / image_height:.0%}"))
            for issue in issues[previous:]:
                if issue["code"] in {"page_turn_review", "sparse_last_page"}:
                    y = y1 / image_height
                    issue["region"] = [x0/image_width, max(0, y-.06), x1/image_width, min(1, y+.02)]
                else:
                    # Highlight the closest ink-bearing edge, including the printable margin.
                    distances = (x0, y0, image_width-x1, image_height-y1)
                    issue["region"] = ([0,0,.06,1], [0,0,1,.06], [.94,0,1,1], [0,.94,1,1])[
                        distances.index(min(distances))]
        first_text = reader.pages[0].extract_text() or ""
        if title.casefold() not in first_text.casefold():
            issues.append(finding("missing_title", "warning", "首页未检测到曲名文字", page=1,
                                  evidence=f"期望：{title}"))
        normalized_text = " ".join(first_text.casefold().split())
        if " ".join(instrument.casefold().split()) not in normalized_text:
            issues.append(finding("missing_part_name", "warning", "首页未检测到声部名", page=1,
                                  evidence=f"期望：{instrument}"))
    finally:
        document.close()
    return result


def render_page_png(path: Path, page_number: int, *, width: int = 1200) -> bytes:
    document = pdfium.PdfDocument(path)
    try:
        if not 1 <= page_number <= len(document):
            raise ValueError(f"Page {page_number} is out of range")
        page = document[page_number - 1]
        page_width, _ = page.get_size()
        picture = page.render(scale=width / page_width).to_pil()
        page.close()
        stream = io.BytesIO()
        picture.save(stream, format="PNG")
        return stream.getvalue()
    finally:
        document.close()


def svg_measure_visibility(svg, page):
    """Record effective visibility of musical rests and notes on each staff."""
    import xml.etree.ElementTree as ET

    measures = []
    def visit(node, visibility, displayed, measure=None, staff=None):
        visibility = node.get("visibility", visibility)
        displayed = displayed and node.get("display") != "none"
        classes = node.get("class", "").split()
        if "measure" in classes:
            measure = []
            measures.append((page, measure))
        if measure is not None and "staff" in classes:
            staff = []
            measure.append(staff)
        if staff is not None and set(classes).intersection(("note", "rest", "mRest", "multiRest")):
            staff.append(displayed and visibility not in ("hidden", "collapse"))
        for child in node:
            visit(child, visibility, displayed, measure, staff)
    visit(ET.fromstring(svg), "visible", True)
    return measures


def visibility_findings(engraving, rendered):
    measures = engraving.findall("./part/measure")
    if len(measures) != len(rendered):
        return [finding("measure_mapping", "review", "渲染小节与源谱需人工核对（含合并休止）")]
    issues = []
    for ordinal, (measure, (page, staves)) in enumerate(zip(measures, rendered), 1):
        printed = measure.get("number", str(ordinal))
        hidden = any(staff and not any(staff) for staff in staves)
        uncertain = not staves or any(not staff or not all(staff) for staff in staves)
        if hidden or uncertain:
            # Hidden music on one staff of a grand staff may be intentional.
            required = hidden and len(staves) == 1 and any(
                n.get("print-object") != "no" for n in measure.findall("note"))
            issue = finding("measure_visibility", "error" if required else "review",
                            f"第 {printed} 小节谱表可见性需核对", page=page,
                            evidence=f"源谱序号 {ordinal}，渲染谱表音符或休止可见状态 {staves}")
            issue.update(measure_index=ordinal, measure_number=printed)
            issues.append(issue)
    return issues
