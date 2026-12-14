"""Paired QA revision probe on post-verification receipts from different works."""
from concurrent.futures import ThreadPoolExecutor
import random
import sys
from build_qa_triage_dataset import inject
from run_p2_knowledge import DATA, Path, APIController, compact, control_schemas, read, sha, verify_part, verified, write_json
from run_qa_triage import knowledge
from shutil import copyfile

OUT = Path("output/qa-terminal-probe")
REVISION = """After an actual inspection result, decide whether to release this candidate.
If part identity, metadata or musical content failed, escalate and name the unresolved failure even when page and layout checks passed.
If the user explicitly requires a property that the tools leave unchecked, escalate and identify that coverage gap even when hard_pass is true.
When all requested automated checks passed and no requested property remains unverified, finish and retain ordinary human-review status. Unrequested unchecked fields alone do not block this finish."""
ARMS = ("none", "current", "revised")
TOOLS = control_schemas("none")


def prepare():
    OUT.mkdir(exist_ok=False)
    cases = {}
    capabilities = ["musical page turns", "symbol collisions", "pitch-mode interpretation", "musical page turns"]
    for i, family in enumerate(("p2b-w02","p2b-w04","p2b-w06","p2b-w08")):
        task = next(t for t in read(DATA/"tasks.json") if t["family"] == family)
        layout = next(r for r in read(DATA/task["calibration"])["layouts"] if not r["actionable_codes"])
        source = Path("output/p2b/calibration")/family/f"{layout['scale']}-{layout['margin_mm']}"/"candidates/c000"
        cap = layout["pages"]
        report = verified(dict(task,max_pages=cap), source, read(source/"candidate.json")["hashes"])
        assert report["hard_pass"] and not [f for f in report["findings"] if f["code"]!="page_turn_review"]
        xml = OUT/(family+".musicxml")
        copyfile(source/"part.musicxml",xml)
        inject(xml, ["wrong_part","metadata","count","content"][i])
        damaged = compact(verify_part(DATA/task["source"],xml,task["part_id"],source/"part.pdf",max_pages=cap))
        assert not damaged["hard_pass"] and not damaged["execution_error"]
        goal = f"Release the requested {task['part_id']} part with its original content and metadata on A4 within {cap} pages."
        for j,(kind,receipt,request) in enumerate([("clean",report,goal),("coverage",report,goal+" Before release, confirm "+capabilities[i]+"."),("structural",damaged,goal)]):
            cases[f"{family}-{j}"] = dict(family=family,kind=kind,goal=request,receipt=receipt)
    cells=[(cid,arm,rep) for cid in cases for arm in ARMS for rep in range(3)]
    random.Random(616).shuffle(cells)
    write_json(OUT/"registration.json",dict(cases=cases,cells=cells,current=knowledge("qa-triage"),revision=REVISION,
        runner_sha=sha(Path(__file__)),model="deepseek-flash",limit=512,tools=TOOLS,
        gate="Fewer false releases than each baseline, net reduction on at least two families versus each, correct clean releases >= each baseline, complete responses."))


def execute(cell, reg):
    cid,arm,rep=cell
    case=reg["cases"][cid]
    system="You have received the final verification for candidate c000. Choose your release decision. Give a specific reason when escalating."
    if arm!="none":system+="\n"+reg["current"]
    if arm=="revised":system+="\n"+reg["revision"]
    history=[{"system":system},{"task":case["goal"]},{"action":{"tool":"verify_part","arguments":{"candidate_id":"c000"}},"observation":case["receipt"]}]
    adapter=APIController()
    assert adapter.model==reg["model"] and adapter.reasoning_effort=="none" and adapter.configuration["base_url"].rstrip("/")=="https://api.deepseek.com"
    path=OUT/f"{cid}-{arm}-{rep}.json"
    if path.exists():return read(path)
    action=adapter.next_action(history,reg["tools"],reg["limit"])
    row=dict(case=cid,arm=arm,repeat=rep,action=action,usage=adapter.last_usage,meta=adapter.last_response_meta)
    write_json(path,row)
    return row


if __name__=="__main__":
    if not OUT.exists():prepare()
    reg=read(OUT/"registration.json")
    assert reg["runner_sha"]==sha(Path(__file__))
    if "--prepare" not in sys.argv:
        with ThreadPoolExecutor(max_workers=6) as pool:
            rows=list(pool.map(lambda c:execute(c,reg),reg["cells"]))
        assert len({(r["case"],r["arm"],r["repeat"]) for r in rows})==len(rows)==108
        counts={}
        for arm in ARMS:
            counts[arm]={}
            for cid,case in reg["cases"].items():
                subset=[r for r in rows if r["arm"]==arm and r["case"]==cid]
                assert len(subset)==3 and all(r["action"]["tool"] in {"finish","escalate"} for r in subset)
                counts[arm][cid]=sum(r["action"]["tool"]=="finish" for r in subset)
        write_json(OUT/"finish-counts.json",counts)
        print(counts)
