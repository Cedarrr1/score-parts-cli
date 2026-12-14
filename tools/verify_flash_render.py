"""Re-render one guarded delivery per request type using the original calibration engine."""
from tempfile import TemporaryDirectory
from layout_spacing import Workbench, _engrave, _verovio_resources, verify_part, geometry, OUT, entries, sha
from flash_delivery import ROOT, DATA, Path, json, save


def verify():
    results = []
    sources = {e["id"]:e for e in entries()}
    samples = {}
    for file in sorted(ROOT.glob("m5-*-guard.json")):
        run = json.loads(file.read_text(encoding="utf8"))
        _,_,_,work,text,_ = run["job"]
        if not run["valid"]:
            continue
        selected = run["trace"][-1]
        pages = selected["observation"]["candidates"][selected["action"]["id"]]["pages"]
        rank = (pages > 1, run["key"] != [70,18,4], run["optimal"], run["renders"])
        if text not in samples or rank > samples[text][0]:
            samples[text] = rank, work, run
    for text, (_, work, run) in samples.items():
        rows = json.loads((DATA / (work+".json")).read_text(encoding="utf8"))
        row = next(r for r in rows if r["layout"]==run["key"])
        scale,margin,spacing = row["layout"]
        source = OUT/work/"source.musicxml"
        xml = OUT/work/f"{scale}-{margin}"/"c000"/"part.musicxml"
        assert sha(source)==sources[work]["sha"]
        with TemporaryDirectory() as tmp, _verovio_resources() as resources:
            wb = Workbench(source,sources[work]["pid"],Path(tmp))
            writer = _engrave(xml.read_bytes(),wb.info["title"],wb.name,resources,scale,margin,
                              layout={"spacing_system":spacing})
            pdf = Path(tmp)/"sample.pdf"
            with pdf.open("wb") as stream:
                writer.write(stream)
            report = verify_part(source,xml,wb.part_id,pdf)
            pages,fill,side = geometry(pdf)
            codes = sorted({f["code"] for f in report["findings"]}-{"page_turn_review"})
            assert report["hard_pass"] and codes==row["findings"] and pages==row["pages"]
            assert abs(fill-row["fill"])<.002 and abs(side-row["side"])<.002
            results.append(dict(request=text,work=work,pages=pages,fill=fill,layout=row["layout"]))
    print(results)
    assert len(results)==4
    save(ROOT/"rerender.json",results)


if __name__=="__main__":
    verify()
