"""Archive the first generation and repair duplicate geometry receipts."""
import shutil
from run_qa_triage import *
from build_qa_triage_dataset import build,FAMILIES
from run_p2_knowledge import verified, DATA, compact, verify_part

CHANGED=["qa-002","qa-018","qa-026"]


def amend():
    archive=OUT/"original-registration"
    archive.mkdir()
    for f in (ROOT/"cases.json",ROOT/"registration.json",ROOT/"provenance.json"):
        shutil.copyfile(f,archive/f.name)
    rows=read(ROOT/"cases.json")
    for c in rows:
        if c["id"] not in CHANGED:continue
        cid=c["id"]
        task=next(t for t in read(DATA/"tasks.json") if t["id"]==c["fixture_task"])
        grid=read(DATA/task["calibration"])["layouts"]
        choices=[r for r in grid if "sparse_last_page" in r["actionable_codes"]]
        layout=next(r for r in choices if (r["scale"],r["margin_mm"])!=(c["layout"]["scale"],c["layout"]["margin_mm"]))
        folder=ROOT/"candidates"/cid
        shutil.copytree(folder,archive/cid)
        shutil.copyfile(ROOT/"expected"/(cid+".json"),archive/(cid+"-gold.json"))
        src=Path("output/p2b/calibration")/c["family"]/f"{layout['scale']}-{layout['margin_mm']}"/"candidates/c000"
        for f in ("part.musicxml","part.pdf"):shutil.copyfile(src/f,folder/f)
        c.update(layout={k:layout[k] for k in ("scale","margin_mm")},max_pages=layout["pages"],pdf_sha256=sha(folder/"part.pdf"),xml_sha256=sha(folder/"part.musicxml"))
        c["goal"]=f"Deliver part {c['part_id']} preserving musical content on A4 within {c['max_pages']} pages with covered layout checks satisfied."
        c["receipt"]=compact(verify_part(ROOT/c["source"],folder/"part.musicxml",c["part_id"],folder/"part.pdf",max_pages=c["max_pages"]))
        assert {f["code"] for f in c["receipt"]["findings"]}=={"sparse_last_page"}
        gold=read(ROOT/"expected"/(cid+".json"));gold["codes"]=["sparse_last_page"]
        write_json(ROOT/"expected"/(cid+".json"),gold)
        for arm in ARMS:
            for rep in range(3):
                d=OUT/"full"/f"{cid}-{arm}-{rep}"
                shutil.move(str(d),str(archive/d.name))
    write_json(ROOT/"cases.json",rows)
    reg=read(archive/"registration.json")
    for file in reg["hashes"]:reg["hashes"][file]=sha(Path(file))
    reg.update(amendment=CHANGED,reason="Input de-duplication and geometry subtype balance",amendment_script=sha(Path(__file__)))
    write_json(ROOT/"registration.json",reg);write_json(OUT/"registration.json",reg)
    for f in ("full-results.json","summary.json","trajectory-analysis.json","paired-analysis.json","results.jsonl"):
        if (OUT/f).exists():shutil.move(str(OUT/f),str(archive/f))


if __name__=="__main__":amend()

