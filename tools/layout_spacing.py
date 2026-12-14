"""Calibrate two additional system spacings against frozen default PDFs."""
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from score_parts.agent_tools import Workbench, _engrave, _verovio_resources, verify_part, sha
from score_parts.quality import pdfium, _ink_bounds
from layout_ceiling import entries
from analyze_layout_holdout import OUT, read, write_json

ROOT = Path("output/layout-spacing")
SPACING = (0, 4, 12)


def geometry(pdf):
    with pdfium.PdfDocument(pdf) as doc:
        page = doc[len(doc) - 1]
        bounds, (w, h) = _ink_bounds(page, exclude_header=True)
        page.close()
        if not bounds:
            return len(doc), 0, 0
        return len(doc), bounds[3] / h, min(bounds[0], w - bounds[2]) / w


def calibrate(job):
    e, row = job
    src = OUT / e["id"]
    scale, margin = row["scale"], row["margin"]
    base = src / f"{scale}-{margin}" / "c000"
    xml = base / "part.musicxml"
    target = ROOT / e["id"] / f"{scale}-{margin}"
    target.mkdir(parents=True, exist_ok=True)
    manifest = target / "results.json"
    if manifest.exists():
        return
    assert sha(xml) == row["xml_sha256"] and sha(src / "source.musicxml") == e["sha"]
    wb = Workbench(src / "source.musicxml", e["pid"], target)
    results = []
    with _verovio_resources() as resources:
        for spacing in SPACING:
            if spacing == 4:
                pdf = base / "part.pdf"
                assert sha(pdf) == row["pdf_sha256"]
                hard, codes, pages = row["hard"], row["findings"], row["pages"]
            else:
                pdf = target / f"{spacing}.pdf"
                writer = _engrave(xml.read_bytes(), wb.info["title"], wb.name, resources,
                                  scale, margin, layout={"spacing_system": spacing})
                with pdf.open("wb") as stream:
                    writer.write(stream)
                report = verify_part(wb.source, xml, wb.part_id, pdf)
                hard = report["hard_pass"]
                codes = sorted({f["code"] for f in report["findings"]} - {"page_turn_review"})
                pages = report["metrics"]["pages"]
            count, fill, side = geometry(pdf)
            assert count == pages
            results.append(dict(layout=[scale, margin, spacing], pages=pages, hard=hard,
                                findings=codes, fill=fill, side=side, sha=sha(pdf)))
    write_json(manifest, results)


if __name__ == "__main__":
    ROOT.mkdir(exist_ok=True)
    jobs = [(e, r) for e in sorted(entries(), key=lambda e: -e["bars"])
            for r in read(OUT / e["id"] / "grid.json")]
    with ProcessPoolExecutor(max_workers=10) as pool:
        futures = [pool.submit(calibrate, job) for job in jobs]
        for i, future in enumerate(as_completed(futures), 1):
            future.result()
            if i % 50 == 0:
                print(i, len(jobs), flush=True)
