from functools import partial
from g5_pool import ROOT, prepare, read, render, ProcessPoolExecutor

OUT=ROOT.parent/"g7e"
if __name__=="__main__":
    used=read(ROOT/"works.json")
    works=prepare(OUT,"g7e/",[e["family"] for e in used])
    assert len({e["family"] for e in works})==20
    assert not {e["sha"] for e in works}.intersection(e["sha"] for e in used)
    with ProcessPoolExecutor(5) as p:
        list(p.map(partial(render,root=OUT),works))

