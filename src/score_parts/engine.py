"""MusicXML parsing and deterministic part engraving."""

from __future__ import annotations

import copy
import hashlib
import html
import io
import os
import re
import shutil
import tempfile
import zipfile
from contextlib import contextmanager
from importlib import resources
from pathlib import Path
from typing import Iterator
from xml.etree import ElementTree as ET

import verovio
from pypdf import PdfReader, PdfWriter
from reportlab.graphics import renderPDF
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import Paragraph
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas
from svglib.svglib import svg2rlg


def _strip_namespaces(root: ET.Element) -> None:
    for element in root.iter():
        if "}" in element.tag:
            element.tag = element.tag.rsplit("}", 1)[1]


def _read_musicxml(path: Path) -> ET.Element:
    if not path.is_file():
        raise ValueError(f"Input file does not exist: {path}")
    if path.suffix.lower() == ".mxl":
        with zipfile.ZipFile(path) as archive:
            members = archive.namelist()
            if "META-INF/container.xml" in members:
                container = ET.fromstring(archive.read("META-INF/container.xml"))
                _strip_namespaces(container)
                rootfile = container.find("./rootfiles/rootfile")
                name = rootfile.get("full-path") if rootfile is not None else None
                if container.tag != "container" or not name or members.count(name) != 1 or name.endswith("/"):
                    raise ValueError("Invalid MXL container: expected a unique declared score file")
            else:
                candidates = [
                    item for item in members
                    if item.lower().endswith((".xml", ".musicxml")) and not item.startswith("META-INF/")
                ]
                if len(candidates) != 1:
                    raise ValueError("MXL without container.xml must contain exactly one score candidate")
                name = candidates[0]
            data = archive.read(name)
    elif path.suffix.lower() in {".musicxml", ".xml"}:
        data = path.read_bytes()
    else:
        raise ValueError("Input must be .mxl, .musicxml, or .xml")
    root = ET.fromstring(data)
    _strip_namespaces(root)
    if root.tag != "score-partwise":
        raise ValueError("Only partwise MusicXML scores are supported")
    if root.find("part-list") is None:
        raise ValueError("MusicXML has no part-list")
    return root


def _display_part_text(value: str) -> str:
    # The XML parser already decoded one layer. Repair escaped XML entities in labels only.
    decoded = re.sub(r"&(?:amp|lt|gt|quot|apos|#[0-9]+|#x[0-9a-fA-F]+);", lambda m: html.unescape(m[0]), value)
    return " ".join(decoded.split())


def _part_name(part: ET.Element, part_id: str) -> str:
    name = _display_part_text(part.findtext("part-name") or "")
    if name and not all(word.isdecimal() for word in name.split()):
        return name
    instruments = list(dict.fromkeys(
        label for element in part.findall("./score-instrument/instrument-name")
        if (label := _display_part_text(element.text or ""))
    ))
    instrument = " / ".join(instruments)
    return " ".join(filter(None, (instrument, name))) or part_id


def _parts(root: ET.Element) -> list[tuple[str, str]]:
    result = []
    actual = {part.get("id") for part in root.findall("part")}
    for part in root.findall("./part-list/score-part"):
        part_id = part.get("id")
        if part_id in actual:
            result.append((part_id, _part_name(part, part_id)))
    if not result:
        raise ValueError("MusicXML has no instrument parts")
    return result


def inspect_score(path: Path) -> dict:
    root = _read_musicxml(path)
    counts = {part.get("id"): len(part.findall("measure")) for part in root.findall("part")}
    return {
        "source": str(path.resolve()),
        "title": _title(root, path.stem),
        "parts": [
            {"id": part_id, "name": name, "measures": counts[part_id]}
            for part_id, name in _parts(root)
        ],
    }


def _title(root: ET.Element, fallback: str) -> str:
    for candidate in (
        root.findtext("work/work-title"),
        root.findtext("movement-title"),
        *[element.text for element in root.findall("./credit/credit-words")],
    ):
        if candidate and candidate.strip():
            return candidate.strip().splitlines()[0].strip()
    return fallback


def _safe_name(value: str) -> str:
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", value).strip(" .")
    if not value:
        value = "Untitled"
    if value.upper().split(".")[0] in {
        "CON", "PRN", "AUX", "NUL", "COM1", "COM2", "COM3", "COM4",
        "LPT1", "LPT2", "LPT3", "LPT4",
    }:
        value = f"_{value}"
    return value[:100].rstrip(" .")


def _single_part(root: ET.Element, part_id: str) -> bytes:
    result = copy.deepcopy(root)
    for part in list(result.findall("part")):
        if part.get("id") != part_id:
            result.remove(part)
    part_list = result.find("part-list")
    for child in list(part_list):
        if child.tag != "score-part" or child.get("id") != part_id:
            part_list.remove(child)
    for measure in result.findall("./part/measure"):
        for print_element in list(measure.findall("print")):
            measure.remove(print_element)
    for credit in list(result.findall("credit")):
        result.remove(credit)
    return ET.tostring(result, encoding="utf-8", xml_declaration=True)


def _measure_fingerprint(root: ET.Element, part_id: str) -> str:
    part = next((part for part in root.findall("part") if part.get("id") == part_id), None)
    if part is None:
        raise ValueError(f"Missing part: {part_id}")
    digest = hashlib.sha256()
    for measure in part.findall("measure"):
        digest.update((measure.get("number") or "").encode("utf-8"))
        for child in measure:
            if child.tag != "print":
                digest.update(ET.tostring(child, encoding="utf-8"))
    return digest.hexdigest()


def _pdf_from_svg(svg: str, *, fit_music=False, margin_mm=12) -> bytes:
    drawing = svg2rlg(io.BytesIO(svg.encode("utf-8")))
    return _drawing_pdf(drawing, fit_music=fit_music, margin_mm=margin_mm)


def _drawing_pdf(drawing, *, fit_music=False, margin_mm=12, common_fit=None, top=58) -> bytes:
    if drawing is None or not drawing.width or not drawing.height:
        raise RuntimeError("SVG engraving could not be converted to PDF")
    stream = io.BytesIO()
    page = canvas.Canvas(stream, pagesize=(595.276, 841.890))
    if fit_music:
        # Reserve the header and fit the music uniformly inside the print area.
        x0, y0, x1, y1 = drawing.getBounds()
        margin = margin_mm * 72 / 25.4
        width = 595.276 - 2 * margin
        if common_fit:
            x0, x1, factor = common_fit
        else:
            factor = min(width / (x1 - x0), (841.890 - top - margin) / (y1 - y0))
        page.translate(margin + (width - factor * (x1 - x0)) / 2, 841.890 - top)
        page.scale(factor, factor)
        page.translate(-x0, -y1)
    else:
        page.scale(595.276 / drawing.width, 841.890 / drawing.height)
    renderPDF.draw(drawing, page, 0, 0)
    page.save()
    return stream.getvalue()


def _header_font(text: str) -> str:
    if text.isascii():
        return "Helvetica"
    font_name = "ScorePartsCJK"
    if font_name in pdfmetrics.getRegisteredFontNames():
        return font_name
    for file in ("msyh.ttc", "simsun.ttc", "msjh.ttc"):
        path = Path("C:/Windows/Fonts") / file
        if path.exists():
            pdfmetrics.registerFont(TTFont(font_name, str(path), subfontIndex=0))
            return font_name
    pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
    return "STSong-Light"


def _page_label(title: str, instrument: str, page: int) -> bytes:
    title_font = _header_font(title)
    instrument_font = _header_font(instrument)
    stream = io.BytesIO()
    paper = canvas.Canvas(stream, pagesize=(595.276, 841.890))
    center = 595.276 / 2
    if page == 1:
        title_size = 18.0
        while title_size > 9 and pdfmetrics.stringWidth(title, title_font, title_size) > 525:
            title_size -= 1
        paper.setFont(title_font, title_size)
        paper.drawCentredString(center, 841.890 - 25.5, title)
        paper.setFont(instrument_font, 11)
        paper.drawCentredString(center, 841.890 - 42.5, instrument)
    else:
        paper.setFont(title_font, 9)
        paper.drawString(51.02, 841.890 - 31.18, title[:80])
        paper.setFont(instrument_font, 9)
        paper.drawCentredString(center, 841.890 - 31.18, instrument[:80])
        paper.setFont("Helvetica", 9)
        paper.drawRightString(544.25, 841.890 - 31.18, str(page))
    paper.save()
    return stream.getvalue()


def _formal_header(title, instrument, movement, composer, number, margin_mm):
    """Draw measured text blocks and return their PDF and the first safe music Y (from top)."""
    width, height = 595.276, 841.890
    margin = margin_mm * 72 / 25.4
    content = width - 2 * margin
    stream = io.BytesIO()
    paper = canvas.Canvas(stream, pagesize=(width, height))

    def block(text, font, size, left, top, available, alignment):
        if not text:
            return 0
        style = ParagraphStyle("header", fontName=font if text.isascii() else _header_font(text),
                               fontSize=size, leading=size * 1.15, alignment=alignment)
        paragraph = Paragraph(html.escape(text), style)
        _, used = paragraph.wrap(available, height)
        paragraph.drawOn(paper, left, height - top - used)
        return used

    if number == 1:
        top = 27
        top += block(title, "Times-Roman", 25, margin, top, content, TA_CENTER)
        if movement:
            top += 2
            top += block(movement, "Times-Italic", 14, margin, top, content, TA_CENTER)
        top += 8
        field = (content - 12) / 2
        part_height = block(instrument, "Helvetica-Bold", 14, margin, top,
                            field if composer else content, TA_LEFT)
        author_height = block(composer, "Times-Roman", 12, margin + field + 12,
                              top, field, TA_RIGHT)
        top += max(part_height, author_height) + 16
    else:
        top = 22
        field = (content - 42) / 2
        title_height = block(title, "Times-Roman", 11, margin, top, field, TA_LEFT)
        part_height = block(instrument, "Helvetica-Bold", 10, margin + field + 8,
                            top, field, TA_CENTER)
        block(str(number), "Times-Roman", 11, width - margin - 26, top, 26, TA_RIGHT)
        top += max(title_height, part_height) + 16
    paper.save()
    return stream.getvalue(), top


@contextmanager
def _verovio_resources() -> Iterator[str]:
    source = Path(resources.files("verovio") / "data")
    if source.is_dir() and str(source).isascii():
        yield str(source)
        return
    candidates = [
        Path(tempfile.gettempdir()),
        Path(os.environ.get("PUBLIC", "C:/Users/Public")) / "Documents",
        Path(os.environ.get("PROGRAMDATA", "C:/ProgramData")),
    ]
    for base in candidates:
        if not str(base).isascii() or not base.is_dir():
            continue
        temporary = None
        try:
            temporary = tempfile.TemporaryDirectory(prefix="score-parts-", dir=base)
            target = Path(temporary.name) / "verovio-data"
            shutil.copytree(source, target)
        except OSError:
            if temporary:
                temporary.cleanup()
            continue
        try:
            yield str(target)
        finally:
            temporary.cleanup()
        return
    raise RuntimeError("No writable ASCII path is available for Verovio font resources")


def _load_engraving(xml, instrument, resource_path, scale, margin_mm, *, preserve_staff_hiding=False, layout=None):
    toolkit = verovio.toolkit(False)
    if not toolkit.setResourcePath(resource_path):
        raise RuntimeError("Verovio could not load its music fonts")
    # SVG is normalized to A4 by _pdf_from_svg. Scale alone would be canceled
    # by that normalization, so vary the virtual paper area relative to scale 70.
    virtual_factor = 70 / scale
    toolkit.setOptions({
        "pageWidth": round(2100 * virtual_factor),
        "pageHeight": round(2970 * virtual_factor),
        "pageMarginLeft": round(margin_mm * 10 * virtual_factor),
        "pageMarginRight": round(margin_mm * 10 * virtual_factor),
        "pageMarginTop": round(200 * virtual_factor),
        "pageMarginBottom": round(130 * virtual_factor),
        "scale": scale,
        "header": "none",
        "footer": "none",
    })
    # The PDF overlay supplies the part identity; suppress the engraver's duplicate
    # score-part label in its private input, keeping the candidate XML intact.
    engraving = ET.fromstring(xml)
    for part in engraving.findall("./part-list/score-part"):
        for tag in ("part-name", "part-abbreviation"):
            label = part.find(tag)
            if label is not None:
                label.text = None
        for tag in ("part-name-display", "part-abbreviation-display"):
            label = part.find(tag)
            if label is not None:
                part.remove(label)
    # Full-score staff hiding (e.g. cutaway rests) does not apply to a standalone part.
    for staff_details in engraving.findall("./part/measure/attributes/staff-details"):
        if not preserve_staff_hiding:
            staff_details.attrib.pop("print-object", None)
    if layout is not None:
        measures = engraving.findall("./part/measure")
        pages = set(layout.get("page_breaks", []))
        systems = set(layout.get("system_breaks", []))
        if pages or systems:
            if any(type(i) is not int or not 2 <= i <= len(measures) for i in pages | systems):
                raise ValueError("断点源小节序号超出范围")
            toolkit.setOptions({"breaks": "encoded"})
        if "spacing_system" in layout:
            toolkit.setOptions({"spacingSystem": layout["spacing_system"]})
        for i, measure in enumerate(measures, 1):
            if i in pages or i in systems:
                measure.insert(0, ET.Element("print", {"new-page" if i in pages else "new-system": "yes"}))
    if not toolkit.loadData(ET.tostring(engraving, encoding="unicode")):
        raise RuntimeError(f"Verovio could not read part: {instrument}")
    return toolkit, engraving


def _engrave(xml: bytes, title: str, instrument: str, resource_path: str, scale: int, margin_mm: int = 12, on_visibility=None, fit_music=False, formal=False, layout=None, on_layout=None) -> PdfWriter:
    if on_layout:
        tagged = ET.fromstring(xml)
        for ordinal, measure in enumerate(tagged.findall("./part/measure"), 1):
            measure.set("id", f"sp-layout-{ordinal}")
        xml = ET.tostring(tagged)
    toolkit, engraving = _load_engraving(xml, instrument, resource_path, scale, margin_mm, layout=layout if layout is not None else ({} if on_layout else None))
    count = toolkit.getPageCount()
    if count < 1:
        raise RuntimeError(f"No pages produced for part: {instrument}")
    writer = PdfWriter()
    rendered_measures = []
    drawings = []
    page_systems = []
    staff_heights = []
    for number in range(1, count + 1):
        svg = toolkit.renderToSVG(number)
        if on_layout:
            svg_root = ET.fromstring(svg)
            systems = []
            for system in (n for n in svg_root.iter() if "system" in n.get("class", "").split()):
                ids = [int(n.get("id").removeprefix("sp-layout-")) for n in system.iter()
                       if n.get("id", "").startswith("sp-layout-") and "measure" in n.get("class", "").split()]
                if ids:
                    systems.append(ids)
            page_systems.append(systems)
            for staff in (n for n in svg_root.iter() if n.get("class") == "staff"):
                ys = [float(match[1]) for n in staff if
                      (match := re.fullmatch(r"M[-\d.]+ ([-\d.]+) L[-\d.]+ \1", n.get("d", "")))]
                if len(set(ys)) == 5:
                    staff_heights.append(max(ys)-min(ys))
        if on_visibility is not None:
            from .quality import svg_measure_visibility
            rendered_measures.extend(svg_measure_visibility(svg, number))
        if fit_music:
            drawings.append(svg2rlg(io.BytesIO(svg.encode("utf-8"))))
        else:
            writer.add_page(PdfReader(io.BytesIO(_pdf_from_svg(svg))).pages[0])
    headers = []
    if formal:
        movement = (engraving.findtext("movement-title") or "").strip()
        composer = (engraving.findtext("identification/creator[@type='composer']") or "").strip()
        for number in range(1, count + 1):
            headers.append(_formal_header(title, instrument, movement if movement != title else "",
                                          composer, number, margin_mm))
    if drawings:
        bounds = [drawing.getBounds() for drawing in drawings]
        left, right = min(b[0] for b in bounds), max(b[2] for b in bounds)
        tops = [top for _, top in headers] if formal else [58] * count
        margin = margin_mm * 72 / 25.4
        factor = (595.276 - 2 * margin) / (right - left)
        for (_, low, _, high), top in zip(bounds, tops):
            available = 841.890 - top - margin
            if available <= 0:
                raise ValueError("Part header exceeds the A4 print area")
            if high > low:
                factor = min(factor, available / (high - low))
        if on_layout:
            # The nested Verovio viewBox uses tenths of its virtual page units.
            viewbox = next(n.get("viewBox") for n in svg_root.iter() if n.get("viewBox"))
            height = float(viewbox.split()[3])
            staff_mm = (min(staff_heights) * drawings[-1].height / height * abs(drawings[-1].contents[0].transform[3]) * factor * 25.4 / 72
                        if staff_heights else None)
            on_layout({"pages": page_systems, "staff_mm": staff_mm})
        for drawing, top in zip(drawings, tops):
            pdf = _drawing_pdf(drawing, fit_music=True, margin_mm=margin_mm,
                               common_fit=(left, right, factor), top=top)
            writer.add_page(PdfReader(io.BytesIO(pdf)).pages[0])
    for number, page in enumerate(writer.pages, 1):
        overlay = headers[number - 1][0] if formal else _page_label(title, instrument, number)
        label = PdfReader(io.BytesIO(overlay)).pages[0]
        page.merge_page(label)
    if on_visibility is not None:
        from .quality import visibility_findings
        on_visibility(visibility_findings(engraving, rendered_measures))
    writer.add_metadata({"/Title": f"{title} - {instrument}"})
    return writer


def convert(input_path: Path, output_dir: Path, *, title: str | None = None,
            chosen_parts: list[str] | None = None, scale: int = 70,
            overwrite: bool = False, filename_pattern: str = "{title} - {part}",
            on_part=None, on_visibility=None, margin_mm: int = 12, fit_music=False, formal=False, layout=None, on_layout=None) -> list[tuple[str, int, Path]]:
    root = _read_musicxml(input_path)
    all_parts = _parts(root)
    title = title or _title(root, input_path.stem)
    requested = set(chosen_parts or [])
    raw_names = {part.get("id"): (part.findtext("part-name") or "").strip()
                 for part in root.findall("./part-list/score-part")}
    unknown = requested - {alias for part_id, name in all_parts
                           for alias in (part_id, name, raw_names.get(part_id))}
    if unknown:
        raise ValueError(f"Unknown part(s): {', '.join(sorted(unknown))}")
    selected = [(part_id, name) for part_id, name in all_parts
                if not requested or requested.intersection((part_id, name, raw_names.get(part_id)))]
    if not 25 <= scale <= 100:
        raise ValueError("Scale must be between 25 and 100")
    if set(re.findall(r"\{([^{}]+)\}", filename_pattern)) - {"title", "part", "id"}:
        raise ValueError("Filename pattern supports only {title}, {part}, and {id}")
    try:
        targets = [output_dir / (_safe_name(filename_pattern.format(
            title=_safe_name(title), part=_safe_name(name), id=_safe_name(part_id))) + ".pdf")
                   for part_id, name in selected]
    except (KeyError, ValueError) as error:
        raise ValueError(f"Invalid filename pattern: {error}") from error
    if len({str(path).casefold() for path in targets}) != len(targets):
        targets = [output_dir / (_safe_name(filename_pattern.format(
            title=_safe_name(title), part=_safe_name(name), id=_safe_name(part_id)))
            + f" - {_safe_name(part_id)}.pdf") for part_id, name in selected]
    if len({str(path).casefold() for path in targets}) != len(targets):
        raise ValueError("Filename pattern produces duplicate PDF filenames")
    existing = [path for path in targets if path.exists()]
    if existing and not overwrite:
        raise FileExistsError(f"Output exists (use --overwrite): {existing[0]}")
    output_dir.mkdir(parents=True, exist_ok=True)
    results = []
    with _verovio_resources() as resource_path:
        for (part_id, name), target in zip(selected, targets):
            if on_part:
                on_part(part_id, name)
            xml = _single_part(root, part_id)
            if _measure_fingerprint(root, part_id) != _measure_fingerprint(ET.fromstring(xml), part_id):
                raise RuntimeError(f"Part content changed during extraction: {name}")
            if on_visibility is None and margin_mm == 12 and not fit_music and not formal and layout is None and on_layout is None:
                writer = _engrave(xml, title, name, resource_path, scale)
            else:
                writer = _engrave(xml, title, name, resource_path, scale, margin_mm,
                                  on_visibility=(lambda issues: on_visibility(part_id, issues)) if on_visibility else None,
                                  fit_music=fit_music or formal or on_layout is not None, formal=formal, layout=layout, on_layout=on_layout)
            with tempfile.NamedTemporaryFile(dir=output_dir, suffix=".pdf", delete=False) as file:
                temporary = Path(file.name)
            try:
                with temporary.open("wb") as file:
                    writer.write(file)
                temporary.replace(target)
            finally:
                temporary.unlink(missing_ok=True)
            results.append((name, len(writer.pages), target))
    return results
