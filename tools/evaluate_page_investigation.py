"""Construct and score the controlled Binchois visibility experiment."""
import json
from pathlib import Path
from time import perf_counter
from unittest.mock import patch
from lxml import etree

from score_parts import engine
from score_parts.investigation import digest, investigate
from score_parts.quality import check_pdf

ROOT = Path(__file__).resolve().parents[1]


def main():
    source = next((ROOT / "output/pilot-offline-20261126/corpus-input").rglob("Binchois.musicxml"))
    out = ROOT / "output/page-investigation/controlled"
    out.mkdir(parents=True, exist_ok=True)
    cases = {"omitted": "已证实", "corrected": "证据支持正常", "withheld_source": "待谱务判断"}
    # Freeze construction labels before invoking either reviewer.
    labels = dict(source_sha256=digest(source), part="P2", page=1, measure_index=4,
                  type="controlled", expected=cases)
    (out / "labels.json").write_text(json.dumps(labels, ensure_ascii=False, indent=2), "utf8")
    render = engine._pdf_from_svg
    rows = []
    for case, expected in cases.items():
        findings = {}
        def render_case(svg):
            if case == "omitted":
                root = etree.fromstring(svg.encode())
                measure = root.xpath('//*[@class="measure"]')[3]
                for event in measure.xpath('.//*[@class="note" or @class="rest" or @class="mRest"]'):
                    event.set("display", "none")
                svg = etree.tostring(root, encoding="unicode")
            return render(svg)
        with patch.object(engine, "_pdf_from_svg", render_case):
            name, pages, pdf = engine.convert(source, out / case, chosen_parts=["P2"],
                                              on_visibility=findings.__setitem__, overwrite=True)[0]
        part = dict(id="P2", file=pdf.name, pages=pages, name=name, scale=70, margin_mm=12)
        rules = check_pdf(pdf, engine.inspect_score(source)["title"], name, 17)["findings"] + findings["P2"]
        issue = dict(page=1, measure_index=4, code="measure_visibility", source="local")
        started = perf_counter()
        path, report = investigate(pdf.parent, labels, part, issue, source if case != "withheld_source" else None)
        rows.append(dict(case=case, expected=expected, verdict=report["verdict"], report=str(path.relative_to(out)),
                         region=report.get("region"), rule_errors=[r["code"] for r in rules if r["severity"]=="error"
                                                                  and r.get("measure_index")==4],
                         seconds=round(perf_counter()-started,3)))
    (out / "results.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2), "utf8")
    assert all(r["expected"] == r["verdict"] for r in rows), rows


if __name__ == "__main__":
    main()

