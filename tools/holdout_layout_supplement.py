"""Add a separately registered strictly compressible case, selected without model scores."""
import io,zipfile
from concurrent.futures import ProcessPoolExecutor
import run_holdout_ablation as exp
from run_holdout_ablation import Path,Workbench,write_json,read,sha

BASE=exp.OUT
DEST=BASE/"layout-supplement"

def one(cell):
    exp.OUT=DEST
    return exp.run(cell)

if __name__=="__main__":
    DEST.mkdir()
    z=zipfile.ZipFile(next(Path("tmp/holdout-corpus").glob("*.whl")))
    for path in ("joplin/maple_leaf_rag.mxl","mozart/k155/movement1.mxl","mozart/k156/movement1.mxl"):
        key=path.split("/")[0]+path.split("/")[-2]
        src=DEST/(key+".musicxml")
        m=zipfile.ZipFile(io.BytesIO(z.read("music21/corpus/"+path)))
        src.write_bytes(m.read(next(n for n in m.namelist() if not n.startswith("META") and n.endswith((".xml",".musicxml")))))
        wb=Workbench(src,"P1",DEST/("calibration-"+key))
        wb.call("extract_part",{})
        a=wb.call("render_part",dict(candidate_id="c000",scale=70,margin_mm=18))
        b=wb.call("apply_layout_patch",dict(candidate_id="c000",scale=60,margin_mm=12))
        initial=a["artifacts"][0]["verification"]["metrics"]["pages"]
        v=b["artifacts"][0]["verification"];target=v["metrics"]["pages"]
        if target<initial and v["hard_pass"] and not (exp.codes(v)-{"sparse_last_page"}):break
    else:raise ValueError("No compressible fixture")
    reg=read(BASE/"registration.json")
    reg.update(works={key:dict(path=path,sha=sha(src))},cases=[dict(work=key,goal=f"我需要 P1 的完整分谱，请压到 {target} 页以内。",kind="compression",target="P1",reply=None,groups=[],cap=target)],cells=[(0,a,r) for r in range(2) for a in exp.ARMS],initial_pages=initial,target=target,supplement_sha=sha(Path(__file__)))
    write_json(DEST/"registration.json",reg)
    with ProcessPoolExecutor(max_workers=4) as pool:rows=list(pool.map(one,reg["cells"]))
    write_json(DEST/"results.json",rows)

