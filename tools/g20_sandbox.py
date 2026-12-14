"""G20 paired device strategies. Offline by default, --run fills new caches only."""
import hashlib
import json
import sys
from pathlib import Path
import g19_sandbox as old

b = old.b
OUT = Path("output/g20")
COT = old.RULE + """
Think step by step before selecting each action. Check the requested end state,
current evidence and any unmet prerequisites. Return only the usual JSON tool
action or final answer. Do not include reasoning."""
REACT = old.RULE + """
Use a ReAct loop. Each turn, compare the latest environment observation with
the outstanding subgoal. Select one next subgoal and one action. Add a single
"subgoal" label to each JSON tool call: inspect, prerequisite, change, or verify.
Prior labels are paired with the actual observations in history. Update the
next action from observed results. For the final answer use only "answer".
Do not include reasoning."""
NEW = {"cot": COT, "react": REACT}
ARMS = ["direct","state","prompt","cot","react","plan","dependency"]
LABELS = ("inspect","prerequisite","change","verify")


def load(path):
    return json.loads(path.read_text(encoding="utf8"))


class Agent(b.Agent):
    def __init__(self, arm, api):
        super().__init__("state")
        self.api = api
        self.strategy = arm
        self.labels = []
        self.keys = []

    def infer(self, obs):
        if self.strategy == "react":
            assert len(obs["history"]) == len(self.labels)
            obs = dict(obs, history=[dict(event, subgoal=label)
                                     for event,label in zip(obs["history"], self.labels)])
        prompt = NEW[self.strategy]
        key = hashlib.sha256(json.dumps([b.MODEL,prompt,obs],sort_keys=True).encode()).hexdigest()
        path = OUT/"cache"/(key+".json")
        if not path.exists():
            if self.api is None:
                raise RuntimeError("Missing G20 response. Pass --run to fill cache.")
            b.fixed(path,b.ask(self.api,prompt,obs))
        response = load(path)
        assert response["observation"] == obs and response["model"] == b.MODEL
        self.tokens += response["usage"]["total_tokens"]
        self.keys.append(key)
        self.api_calls += 1
        action = dict(response["action"])
        if self.strategy=="react" and not isinstance(action.get("answer"),str):
            label = action.pop("subgoal",None)
            self.labels.append(label if label in LABELS else "missing")
        return action


def play(name, scenario, arm, api):
    agent = Agent(arm,api)
    ctx = scenario.play({b.R.AGENT:agent,b.R.EXECUTION_ENVIRONMENT:b.ExecutionEnvironment()},name)
    res = scenario.evaluation.evaluate(ctx,scenario.max_messages)
    scores = [float(v[1]) for v in res.milestone_mapping.values()]
    if not name.startswith("get_"):
        assert len(scores) in (2,3)
    assert agent.api_calls <= 8
    return dict(name=name,arm=arm,similarity=res.similarity,minefield=res.minefield_similarity,
                calls=agent.api_calls,tokens=agent.tokens,errors=agent.failed,
                guarded=agent.guard,trace=agent.trace,turns=res.turn_count,milestones=scores,
                write_ok=None if name.startswith("get_") else min(scores[:-1])>=.999999,
                tools=sum("executed" in t for t in agent.trace),keys=agent.keys,labels=agent.labels)


def summary(rows):
    out = {}
    for arm in ARMS:
        group = [x for x in rows if x["arm"]==arm]
        out[arm] = dict(n=len(group),similarity=sum(t["similarity"] for t in group)/len(group),
                        write_ok=sum(t["write_ok"] is True for t in group),
                        **{k:sum(t[k] for t in group) for k in ("calls","tools","errors","guarded","tokens")})
    return out


def main():
    (OUT/"cache").mkdir(parents=True,exist_ok=True)
    prior = load(old.OUT/"traces.json")
    old_plan = load(old.OUT/"plan.json")
    assert old_plan["model"]==b.MODEL and old_plan["names"]==b.NAMES and old_plan["rule"]==old.RULE
    for name,sha in old_plan["scripts"].items():
        assert old.digest(name)==sha
    b.fixed(OUT/"plan.json",dict(model=b.MODEL,names=b.NAMES,arms=ARMS,new_prompts=NEW,
            source=old.digest(old.OUT/"traces.json"),script=old.digest(Path(__file__)),
            adapter=old.digest(Path("src/score_parts/flash_layout.py")),limit=8,
            criteria="G19 single run per task. ReAct labels are annotations only; missing labels counted, no retry. "
                     "Reuse G19. Report pre-answer milestones, tool exceptions, decisions, tools, tokens and similarity."))
    scenarios = {**b.named_single_tool_call_scenarios(b.ToolBackend.DEFAULT),
                 **b.named_multiple_tool_call_scenarios(b.ToolBackend.DEFAULT)}
    api = b.client() if "--run" in sys.argv else None
    rows = list(prior)
    for i,name in enumerate(b.NAMES):
        for arm in list(NEW)[::1 if i%2==0 else -1]:
            rows.append(play(name,scenarios[name],arm,api))
        print(name,[(x["arm"],x["write_ok"],x["errors"],x["calls"]) for x in rows[-2:]],flush=True)
    assert len(rows)==len({(x["arm"],x["name"]) for x in rows})==70
    low = [r for r in rows if "low_battery" in r["name"]]
    assert len(low)==42
    totals = summary(rows)
    assert {k:totals[k] for k in old.ARMS}==load(old.OUT/"summary.json")
    labels = [s for r in rows for s in r.get("labels",[])]
    audit = dict(low_battery=summary(low),labels=len(labels),missing=labels.count("missing"),
                 new_inputs=len({k for r in rows if r["arm"] in NEW for k in r["keys"]}))
    b.fixed(OUT/"traces.json",rows)
    b.fixed(OUT/"summary.json",totals)
    b.fixed(OUT/"audit.json",audit)
    print({k:totals[k] for k in NEW},audit["new_inputs"],audit["missing"])


if __name__=="__main__":
    main()
