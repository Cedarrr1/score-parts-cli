"""Development comparison using the original agent entry point."""
from concurrent.futures import ProcessPoolExecutor
import random
from unittest.mock import patch
from contextlib import nullcontext
from run_p2_knowledge import DATA, Path, read, verified, codes, APIController, sha, write_json, skill_library
from score_parts.agent import run

DEST = Path("output/p2b-three-development")


def cell_run(cell):
    name, arm, rep = cell
    t = next(t for t in read(DATA/"tasks.json") if t["id"] == name)
    d = DEST/f"{name}-{arm}-{rep}"
    # Only the initial context changes in the direct arm. No loading tools.
    kb = skill_library.body("layout-repair")+"\n"+skill_library.reference("layout-repair")
    injection = patch.object(skill_library, "context", return_value=kb) if arm=="direct" else nullcontext()
    adapter = APIController()
    assert adapter.model=="deepseek-flash" and adapter.reasoning_effort=="none" and adapter.configuration["base_url"].rstrip("/")=="https://api.deepseek.com"
    with injection:
        rc = run(DATA/t["source"],t["part_id"],d,controller="agent",adapter=adapter,
                 skill_mode="progressive" if arm=="progressive" else "none",variant="D2",
                 token_budget=64000,task_id=name,repeat=rep,initial_layout=t["initial_layout"],max_pages=t["max_pages"])
    ids = []
    for file in sorted((d/"candidates").glob("*/candidate.json")):
        c=read(file)
        if c.get("layout") and "pdf" in c["hashes"]:
            report=verified(t,file.parent,c["hashes"])
            if report["hard_pass"] and not codes(report):
                ids.append(c["id"])
    return dict(task=name,arm=arm,rep=rep,difficulty=t["difficulty"],targets=ids,stop=rc["stop_reason"],
                selected=rc.get("selected_candidate"),usage=rc["usage"])


if __name__=="__main__":
    DEST.mkdir(exist_ok=False)
    cells=[(t["id"],arm,r) for t in read(DATA/"tasks.json") if t["split"]=="development"
           for arm in ("none","direct","progressive") for r in range(3)]
    assert len(cells)==108
    random.Random(20261213).shuffle(cells)
    write_json(DEST/"registration.json",dict(cells=cells,model="deepseek-flash",effort="none",tokens=64000,
        domain_calls=12,modifications=3,control_steps=21,context="legacy",description="D2",load_policy="strict",
        primary="Any independently verified target candidate on feasible repairs",script_sha256=sha(Path(__file__)),
        skill_sha256=skill_library.fingerprint(),tasks_sha256=sha(DATA/"tasks.json")))
    with ProcessPoolExecutor(max_workers=8) as pool:
        rows=list(pool.map(cell_run,cells))
    write_json(DEST/"results.json",rows)
