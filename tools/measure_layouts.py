"""Measure frozen A4 layouts using their original engraving parameters."""
from concurrent.futures import ProcessPoolExecutor
from xml.etree import ElementTree as ET
import re
from score_parts.engine import _load_engraving, _verovio_resources
from score_parts.layout_agent import _page_break, _score_tempo
from layout_spacing import OUT, ROOT, entries, read, write_json, sha, pdfium

DEST = ROOT / "multi"


def measure(e):
    dest = DEST / (e["id"] + ".json")
    src = OUT / e["id"]
    root = ET.parse(src / "source.musicxml").getroot()
    measures = root.find(f"./part[@id='{e['pid']}']").findall("measure")
    rows = []
    with _verovio_resources() as resources:
        for file in sorted((ROOT / e["id"]).glob("*/results.json")):
            base = src / file.parent.name / "c000"
            part = ET.parse(base / "part.musicxml")
            for i, bar in enumerate(part.findall("./part/measure"), 1):
                bar.set("id", f"sp-layout-{i}")
            for row in read(file):
                scale, margin, spacing = row["layout"]
                pdf = base / "part.pdf" if spacing == 4 else file.parent / f"{spacing}.pdf"
                assert sha(pdf) == row["sha"]
                toolkit, _ = _load_engraving(ET.tostring(part.getroot()), "", resources, scale,
                                              margin, layout={"spacing_system": spacing})
                pages, heights = [], []
                with pdfium.PdfDocument(pdf) as doc:
                    assert len(doc) == row["pages"] == toolkit.getPageCount()
                    for n in range(len(doc)):
                        page = doc[n]
                        mm = page.get_size()[1] * 25.4 / 72
                        page.close()
                        svg = ET.fromstring(toolkit.renderToSVG(n + 1))
                        height = float(svg.find(".//{*}svg[@viewBox]").get("viewBox").split()[-1])
                        ids = [int(el.get("id")[10:]) for el in svg.iter()
                               if el.get("id", "").startswith("sp-layout-") and "measure" in el.get("class","").split()]
                        pages.append([ids])
                        for staff in svg.findall(".//*[@class='staff']"):
                            ys = {float(m[1]) for line in staff if
                                  (m := re.fullmatch(r"M[-\d.]+ ([-\d.]+) L[-\d.]+ \1", line.get("d","")))}
                            if len(ys) == 5:
                                # Nested SVG viewport in this svglib export uses 72 pt per 96 px.
                                heights.append((max(ys)-min(ys))*mm/height * 72 / 96)
                valid = [i for p in pages for i in p[0]] == list(range(1,len(measures)+1)) and all(p[0] for p in pages)
                turns = []
                if valid:
                    for i in range(1,len(pages)):
                        tempo = _score_tempo(root, e["pid"], pages[i][0][0])
                        turns.append(_page_break({"pages": pages}, measures, i, score_tempo=tempo))
                rests = [t["rest_seconds"] for t in turns]
                rows.append(dict(row, pdf=str(pdf), staff_mm=round(min(heights), 2) if heights else None,
                                 mapped=valid, turns=turns, rest=min(rests) if rests and None not in rests else None))
    assert len(rows) == 27
    write_json(dest, rows)


if __name__ == "__main__":
    DEST.mkdir(exist_ok=True)
    with ProcessPoolExecutor(8) as pool:
        list(pool.map(measure, [e for e in entries() if e["split"] == "natural"]))

