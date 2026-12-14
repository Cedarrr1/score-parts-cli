"""Paired desktop DP replay on long natural works, retaining rejected PDFs."""
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from layout_ceiling import entries
from build_layout_holdout import OUT, write_json, sha
from score_parts.multi_layout import generate
from score_parts.engine import inspect_score

DEST = Path("output/dp-real")


def replay(e):
    directory = DEST / e["id"]
    directory.mkdir(exist_ok=True, parents=True)
    source = OUT / e["id"] / "source.musicxml"
    assert sha(source) == e["sha"]
    score = dict(source_sha256=e["sha"], title=inspect_score(source)["title"])
    part = dict(id=e["pid"], expected_measures=e["bars"], file="part.pdf")
    audit = []
    generate(directory, source, score, part, lambda n: None, lambda: False,
             layouts=[(70,18,4)], audit=audit)
    for record in audit:
        if "file" in record:
            record["sha"] = sha(directory / record["file"])
    write_json(directory / "audit.json", audit)
    return dict(id=e["id"],family=e["family"],baseline=audit[0]["accepted"],
                dp=audit[1]["accepted"] if len(audit)>1 else None)


if __name__ == "__main__":
    works = [e for e in entries() if e["split"]=="natural" and e["bars"]>=80]
    with ProcessPoolExecutor(4) as pool:
        results = list(pool.map(replay,works))
    write_json(DEST / "summary.json",results)
    print(results)

