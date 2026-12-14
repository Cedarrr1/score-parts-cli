"""G5 independent score pool, chosen before rendering."""
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from xml.etree import ElementTree as ET
import hashlib
import io
import zipfile
from build_layout_holdout import WHEEL, EXCLUDED, STRATA, family, read, write_json, sha
from layout_ceiling import entries
from score_parts.engine import inspect_score
from score_parts.multi_layout import generate

ROOT = Path("output/g5")


def prepare(root=ROOT, salt="g5/", exclude=()):
    ROOT = root
    ROOT.mkdir(exist_ok=True)
    manifest = ROOT / "works.json"
    if manifest.exists():
        return read(manifest)
    used = EXCLUDED | {e["family"] for e in entries()} | set(exclude)
    works = []
    with zipfile.ZipFile(WHEEL) as wheel:
        for member in sorted(wheel.namelist(),key=lambda m:hashlib.sha256((salt+m).encode()).digest()):
            if not member.startswith("music21/corpus/") or not member.endswith((".mxl",".xml")):
                continue
            key = family(member)
            if not key or key in used or key.split("/")[0] not in STRATA or "_old" in key:
                continue
            blob = wheel.read(member)
            if member.endswith(".mxl"):
                with zipfile.ZipFile(io.BytesIO(blob)) as z:
                    blob = z.read(ET.fromstring(z.read("META-INF/container.xml")).find(".//{*}rootfile").get("full-path"))
            parts = ET.fromstring(blob).findall("part")
            if not parts:
                continue
            part = max(parts,key=lambda p:len(p.findall(".//note")))
            bars = len(part.findall("measure"))
            if not 55 <= bars <= 350:
                continue
            d = ROOT / f"g{len(works):02}"
            d.mkdir(exist_ok=True)
            src = d / "source.musicxml"
            src.write_bytes(blob)
            works.append(dict(id=d.name, family=key, source=member, sha=sha(src), bars=bars, pid=part.get("id")))
            used.add(key)
            if len(works)==20:
                break
    write_json(manifest,works)
    return works


def render(e, root=ROOT):
    d = root/e["id"]
    if (d/"audit.json").exists():
        return
    src = d/"source.musicxml"
    assert sha(src)==e["sha"]
    score = dict(source_sha256=e["sha"],title=inspect_score(src)["title"])
    part = dict(id=e["pid"],file="part.pdf",expected_measures=e["bars"])
    audit = []
    rows, errors = generate(d,src,score,part,lambda n:None,lambda:False,
                            layouts=[(70,18,12),(65,15,4),(60,12,0)],audit=audit)
    write_json(d/"audit.json",dict(rows=rows,errors=errors,audit=audit))


if __name__=="__main__":
    works=prepare()
    print(len(works),flush=True)
    with ProcessPoolExecutor(5) as pool:
        list(pool.map(render,works))
