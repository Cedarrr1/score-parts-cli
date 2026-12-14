"""Verify the deployed binding adapter on the untouched G7e responses."""
from collections import Counter
from g7e_pool import OUT, read
from score_parts.layout_router import check_sources, decode_action

if __name__ == "__main__":
    stats = Counter()
    for case in read(OUT / "plan.json")["cases"]:
        for i, turn in enumerate(case["turns"]):
            if turn["route"] != "bindings":
                continue
            response = read(OUT / f"{case['id']}-B-{i}.json")
            action = check_sources(response["observation"], decode_action(response["raw"]))
            if action["tool"] == "clarify":
                stats["clarify"] += 1
            else:
                assert action["arguments"]["bindings"] == turn["bindings"]
                stats["matched"] += 1
    print(stats)

