"""Diagnostic stress set using three diagnostic-only instrumental families."""
from concurrent.futures import ProcessPoolExecutor
from xml.etree import ElementTree as ET
from build_layout_holdout import OUT, read, write_json, sha, worker


def prepare():
    manifest = OUT / "instrumental-extension.json"
    if manifest.exists():
        return read(manifest)["entries"]
    entries = []
    for e in read(OUT / "registration.json")["entries"]:
        if e["split"] != "diagnostic" or e["bars"] < 150:
            continue
        for length in (84, 108, 132, 150):
            root = ET.parse(OUT / e["id"] / "source.musicxml")
            for p in root.findall("part"):
                for bar in p.findall("measure")[length:]:
                    p.remove(bar)
            d = OUT / f"prefix-{e['id']}-{length}"
            d.mkdir(exist_ok=True)
            source = d / "source.musicxml"
            root.write(source, encoding="utf-8", xml_declaration=True)
            entries.append(dict(e, id=d.name, bars=length, sha=sha(source)))
    write_json(manifest, dict(entries=entries, rule="All original diagnostic works >=150 measures, first 84,108,132,150 measures, original assigned part. Same-family pairs prohibited. Exploratory enrichment."))
    return entries


if __name__ == "__main__":
    with ProcessPoolExecutor(max_workers=4) as workers:
        list(workers.map(worker, prepare()))

