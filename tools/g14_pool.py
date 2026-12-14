"""Deterministic selection of new families, before examining any outcomes."""
from functools import partial
from g5_pool import prepare, render, entries, ProcessPoolExecutor, Path, read, sha, WHEEL, write_json

ROOT = Path("output/g14")


def sample():
    used = entries()
    for run in ("g5","g7e","g7f"):
        used.extend(read(ROOT.parent/run/"works.json"))
    families = {w["family"] for w in used}
    hashes = {w["sha"] for w in used}
    works = prepare(ROOT, "g14/frozen1/", families)
    assert len({w["family"] for w in works}) == len({w["sha"] for w in works}) == len(works)
    assert not families.intersection(w["family"] for w in works)
    assert not hashes.intersection(w["sha"] for w in works)
    meta = dict(previous=len(families), corpus=sha(WHEEL), works=sha(ROOT/"works.json"),
                rule="g5_pool 55..350 measures, g14/frozen1/, no outcome filtering",
                excluded=sorted(families))
    if not (ROOT/"sample.json").exists():
        write_json(ROOT/"sample.json",meta)
    assert read(ROOT/"sample.json")==meta
    return works


if __name__=="__main__":
    works = sample()
    print(len(works), [w["family"] for w in works],flush=True)
    with ProcessPoolExecutor(5) as pool:
        list(pool.map(partial(render,root=ROOT),works))

