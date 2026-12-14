"""Run only the receipt-triggered arm against frozen three-arm development cells."""
from concurrent.futures import ProcessPoolExecutor
from functools import partial
from unittest.mock import patch
import run_p2b_three as base

DEST = base.Path("output/p2b-receipt-development")
OLD = base.DEST


def run_cell(cell):
    with patch.object(base, "DEST", DEST), patch.object(base, "run", partial(base.run, trigger_layout_skill=True)):
        return base.cell_run(cell)


if __name__ == "__main__":
    previous = base.read(OLD/"registration.json")
    assert base.sha(base.DATA/"tasks.json") == previous["tasks_sha256"]
    assert base.skill_library.fingerprint() == previous["skill_sha256"]
    cells = [(task, "receipt", rep) for task, arm, rep in previous["cells"] if arm == "direct"]
    assert len(cells) == 36
    DEST.mkdir(exist_ok=False)
    base.write_json(DEST/"registration.json", dict(previous, cells=cells, baseline_sha256=base.sha(OLD/"results.json"),
                    script_sha256=base.sha(base.Path(__file__)), trigger="First valid render with page_only, geometry_only or mixed findings",
                    agent_sha256=base.sha(base.Path("src/score_parts/agent.py"))))
    with ProcessPoolExecutor(max_workers=8) as pool:
        rows = list(pool.map(run_cell, cells))
    base.write_json(DEST/"results.json", rows)
