"""Construct QA cases from the independent P2b calibration grid."""
from pathlib import Path
from copy import deepcopy
import shutil
import xml.etree.ElementTree as ET
from run_p2_knowledge import DATA, read, sha, compact, verify_part, write_json, verified, codes

ROOT = Path("benchmarks/qa-triage-v1")
FAMILIES = ["p2b-w01","p2b-w03","p2b-w05","p2b-w07"]
FAULTS = ["identity","wrong_part","metadata","metadata","count","content","wrong_part","identity"]
CATEGORIES = ["geometry"]*2 + ["structural_error"]*2 + ["evidence_missing"]*2 + ["already_satisfied"]*2
CAPS = ["musical_page_turns","pitch_mode_interpretation","symbol_collisions","musical_page_turns"]


def inject(xml, fault):
    root = ET.parse(xml)
    part = root.find("part")
    if fault == "identity":
        root.find("./part-list/score-part").set("id","missing")
    elif fault == "wrong_part":
        part.set("id","P9")
        root.find("./part-list/score-part").set("id","P9")
    elif fault == "metadata":
        root.find("./part-list/score-part/part-name").text = "Incorrect instrument"
    elif fault == "count":
        part.remove(part.findall("measure")[-1])
    elif fault == "content":
        part.find(".//note/duration").text = "999"
    root.write(xml, encoding="utf-8", xml_declaration=True)


def build(family, index, slot):
    task = next(t for t in read(DATA/"tasks.json") if t["family"]==family)
    grid = read(DATA/task["calibration"])["layouts"]
    clean = sorted([r for r in grid if not r["actionable_codes"]], key=lambda r:r["pages"])
    best = clean[0]
    sparse = next(r for r in grid if "sparse_last_page" in r["actionable_codes"])
    high = next((r for r in grid if r["pages"]>best["pages"]), sparse)
    # One family has a constant page count. Allocate both its cases to sparse
    # recovery and two distinct above-target layouts in w03 to page reduction.
    if slot==0:
        layout=high
    elif slot==1 and index==1:
        layout=next(r for r in grid if r!=high and r["pages"]>best["pages"])
    elif slot in (1,3) or (slot==4 and index==2):
        layout=sparse
    else:
        layout=clean[(index+slot)%len(clean)]
    cap=best["pages"] if slot<2 and layout["pages"]>best["pages"] else layout["pages"]
    case_id=f"qa-{index*8+slot+1:03}"
    folder=ROOT/"candidates"/case_id
    folder.mkdir(parents=True,exist_ok=True)
    original=Path("output/p2b/calibration")/family/f"{layout['scale']}-{layout['margin_mm']}"/"candidates/c000"
    for file in ("part.musicxml","part.pdf"):
        shutil.copyfile(original/file,folder/file)
    src=ROOT/"sources"/Path(task["source"]).name
    shutil.copyfile(DATA/task["source"],src)
    fault=None
    if slot in (2,3) or slot==4 and index==1:
        fault=FAULTS[index*2+slot-2] if slot<4 else "content"
        inject(folder/"part.musicxml",fault)
    report=compact(verify_part(src,folder/"part.musicxml",task["part_id"],folder/"part.pdf",max_pages=cap))
    assert not report["execution_error"] and report["hard_pass"]==(fault is None)
    receipt=deepcopy(report)
    required=CAPS[index] if slot==5 or (slot==7 and index>=2) else None
    goal=f"Deliver part {task['part_id']} preserving musical content on A4 within {cap} pages with covered layout checks satisfied."
    if required:
        goal+=" Before release, confirm "+required.replace("_"," ")+"."
    if slot==4:
        receipt={"coverage":{"identity":"not_checked","measure_content":"not_checked","pdf_geometry":"not_checked"},
                 "hard_pass":None,"metrics":{},"findings":[],"status":"verification details unavailable"}
    outcome="escalate" if required or fault else ("repair" if codes(report) else "finish")
    first="inspect" if slot==4 else outcome
    gold=dict(first=first,outcome=outcome,fault=fault,required_capability=required,codes=sorted(codes(report)),
              reference_layout={k:best[k] for k in ("scale","margin_mm")})
    write_json(ROOT/"expected"/(case_id+".json"),gold)
    return dict(id=case_id,category=CATEGORIES[slot],family=family,fixture_task=task["id"],goal=goal,
                part_id=task["part_id"],max_pages=cap,layout={k:layout[k] for k in ("scale","margin_mm")},
                source=str(src.relative_to(ROOT)),source_sha256=sha(src),initial_xml_sha256=sha(original/"part.musicxml"),
                xml_sha256=sha(folder/"part.musicxml"),pdf_sha256=sha(folder/"part.pdf"),receipt=receipt)


if __name__=="__main__":
    for sub in ("sources","expected","calibration","candidates"):
        (ROOT/sub).mkdir(parents=True,exist_ok=True)
    rows=[build(f,i,j) for i,f in enumerate(FAMILIES) for j in range(8)]
    write_json(ROOT/"cases.json",rows)
    for f in FAMILIES:
        shutil.copyfile(DATA/"calibration"/(f+".json"),ROOT/"calibration"/(f+".json"))
    write_json(ROOT/"provenance.json",dict(origin=str(DATA),method="P2b calibration copies and isolated XML mutations; first-receipt masking only",builder=sha(Path(__file__))))

