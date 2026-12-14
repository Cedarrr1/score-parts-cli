"""Independent works for G7f, including any failed renders."""
from functools import partial
from g5_pool import ROOT, prepare, read, render, ProcessPoolExecutor

OUT = ROOT.parent / "g7f"

if __name__ == "__main__":
    used = read(ROOT / "works.json") + read(ROOT.parent / "g7e/works.json")
    works = prepare(OUT, "g7f/", {e["family"] for e in used})
    families = {e["family"] for e in works}
    assert len(families) == 20 and not families.intersection(e["family"] for e in used)
    assert len({e["sha"] for e in works + used}) == len(works + used)
    with ProcessPoolExecutor(5) as pool:
        list(pool.map(partial(render, root=OUT), works))

