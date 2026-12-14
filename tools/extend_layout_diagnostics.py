"""Prespecified diagnostic enrichment: long madrigals and distinct score prefixes."""
import io,zipfile
from concurrent.futures import ProcessPoolExecutor
from xml.etree import ElementTree as ET
from build_layout_holdout import OUT,WHEEL,read,write_json,sha,family,worker
from pathlib import Path

if __name__=="__main__":
    entries=[]
    used={e["family"] for e in read(OUT/"registration.json")["entries"]}
    with zipfile.ZipFile(WHEEL) as z:
        for member in sorted(z.namelist()):
            if "/monteverdi/" not in member or not member.endswith(".mxl") or "_old" in member:continue
            key=family(member)
            if key in used or key=="monteverdi/madrigal.3.1":continue
            with zipfile.ZipFile(io.BytesIO(z.read(member))) as mz:
                path=ET.fromstring(mz.read("META-INF/container.xml")).find(".//{*}rootfile").get("full-path")
                root=ET.fromstring(mz.read(path))
            parts=root.findall("part")
            i=len(entries);part=parts[i%len(parts)];bars=len(part.findall("measure"))
            if bars<60:continue
            length=min((81,96,111,126)[i%4],bars)
            for p in parts:
                for bar in p.findall("measure")[length:]:p.remove(bar)
            d=OUT/f"diag-{i:03}";d.mkdir()
            src=d/"source.musicxml";ET.ElementTree(root).write(src,encoding="utf-8",xml_declaration=True)
            entries.append(dict(id=d.name,family=key,source=member,sha=sha(src),pid=part.get("id"),split="diagnostic",bars=length,parts=len(parts),cap=(length+39)//40))
            if len(entries)==16:break
    write_json(OUT/"diagnostic-extension.json",dict(rule="First 16 unused sorted Monteverdi works with >=60 measures, alternating part and prefix to enrich medium-length material",entries=entries,script=sha(Path(__file__))))
    with ProcessPoolExecutor(max_workers=3) as pool:list(pool.map(worker,entries))

