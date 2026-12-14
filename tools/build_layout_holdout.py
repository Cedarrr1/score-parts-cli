"""Stratified sampling before rendering, with work-level separate diagnostic pool."""
import hashlib
import io
import random
import re
import sys
import zipfile
from concurrent.futures import ProcessPoolExecutor
from itertools import product
from xml.etree import ElementTree as ET
from evaluate_layout_env import DATA, Path, read, sha, write_json, Workbench, events, artifact_evidence

OUT=Path("output/layout-holdout-v2")
PARAMS=list(product((70,65,60),(12,15,18)))
WHEEL=next(Path("tmp/holdout-corpus").glob("*.whl"))
STRATA={"bach":12,"trecento":8,"monteverdi":10,"mozart":4,"haydn":2,"beethoven":5,
        "handel":1,"schubert":1,"verdi":1,"weber":1,"webern":1,"cpebach":1,"beach":1,"lusitano":1,"liliuokalani":1}
EXCLUDED={"bach/bwv1","monteverdi/madrigal.3.1","mozart/k155","mozart/k156","mozart/k387","beethoven/opus18no1","beethoven/opus18no2"}

def family(member):
    composer,*path=member.removeprefix("music21/corpus/").split("/")
    key=Path(path[0]).stem if len(path)==1 else path[0]
    if composer=="bach":
        m=re.match(r"bwv(\d+)",key)
        if not m:return None
        key="bwv"+m[1]
    if composer=="trecento":
        key=re.sub(r"[-_]?(alt|incipit|variant).*","",key,flags=re.I)
    return composer+"/"+key

def prepare():
    OUT.mkdir()
    entries=[]
    with zipfile.ZipFile(WHEEL) as z:
        for composer,quota in STRATA.items():
            works={}
            for member in sorted(z.namelist()):
                if not member.startswith("music21/corpus/"+composer+"/") or not member.endswith((".mxl",".xml")):continue
                key=family(member)
                if key and key not in EXCLUDED:works.setdefault(key,member)
            ordered=sorted(works,key=lambda k:hashlib.sha256(("layout-v2/"+k).encode()).digest())
            for i,key in enumerate(ordered[:quota]):
                member=works[key];blob=z.read(member)
                if member.endswith(".mxl"):
                    with zipfile.ZipFile(io.BytesIO(blob)) as m:
                        file=ET.fromstring(m.read("META-INF/container.xml")).find(".//{*}rootfile").get("full-path")
                        blob=m.read(file)
                root=ET.fromstring(blob)
                parts=root.findall("part")
                idx=int(hashlib.sha256(key.encode()).hexdigest()[:8],16)%len(parts)
                part=parts[idx];bars=part.findall("measure");pid=part.get("id")
                notes=len(part.findall(".//note"))
                dest=OUT/f"work-{len(entries):03}";dest.mkdir()
                (dest/"source.musicxml").write_bytes(blob)
                entries.append(dict(id=dest.name,family=key,source=member,sha=sha(dest/"source.musicxml"),pid=pid,
                    instrument=next(e.findtext("part-name") for e in root.findall("./part-list/score-part") if e.get("id")==pid),
                    parts=len(parts),bars=len(bars),notes=notes,density=notes/max(1,len(bars)),
                    split="diagnostic" if i%2==1 else "natural",cap=max(1,(len(bars)+39)//40)))
    write_json(OUT/"registration.json",dict(entries=entries,wheel=sha(WHEEL),script=sha(Path(__file__)),
        policy=sha(Path("tools/evaluate_layout_env.py")),dev=sha(DATA/"tasks.json"),quotas=STRATA,excluded=sorted(EXCLUDED),
        natural="hash order per composer, even index. Initial 70/18; one page per 40 measures rounded up; all actionable findings count. No outcome filtering.",
        diagnosis="odd index; enumerate all distinct initial/probe layouts; same start, probe, page count and finding set at start. Probe A drops >=1 page and sparse; B unchanged. Both still fail. Require disjoint successful remaining actions or distinct optimal (largest readable scale then smallest margin) actions. Report separately."))
    return entries

def calibrate(e):
    d=OUT/e["id"];src=d/"source.musicxml";rows=[]
    checkpoint=d/"grid.json"
    if checkpoint.exists():return read(checkpoint)
    facts=events(next(p for p in ET.parse(src).findall("part") if p.get("id")==e["pid"]))
    for scale,margin in PARAMS:
        folder=d/f"{scale}-{margin}"
        wb=Workbench(src,e["pid"],folder)
        assert wb.call("extract_part",{})["ok"]
        res=wb.call("render_part",dict(candidate_id="c000",scale=scale,margin_mm=margin))
        if not res["ok"]:raise ValueError(res["hint"])
        c=res["artifacts"][0];v=c["verification"];files={k:dict(path=Path(c[k]).name,sha256=c["hashes"][k]) for k in ("xml","pdf")}
        proof=artifact_evidence(dict(source=src.name,part_id=e["pid"],musical_facts=facts),d,dict(artifacts=files),Path(c["xml"]).parent)
        assert proof["pages"]==v["metrics"]["pages"]
        rows.append(dict(scale=scale,margin=margin,pages=proof["pages"],findings=sorted({f["code"] for f in v["findings"]}-{"page_turn_review"}),hard=v["hard_pass"],**{k:proof[k] for k in ("xml_sha256","pdf_sha256")}))
    write_json(checkpoint,rows)
    return rows

def worker(e):
    try:calibrate(e)
    except Exception as exc:
        write_json(OUT/e["id"]/"failure.json",dict(error=str(exc)))

if __name__=="__main__":
    rows=read(OUT/"registration.json")["entries"] if OUT.exists() else prepare()
    with ProcessPoolExecutor(max_workers=6) as pool:list(pool.map(worker,rows))

