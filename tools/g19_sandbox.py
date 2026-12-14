"""ToolSandbox G17 extension. No live calls without --run. Uses simulated devices only."""
from pathlib import Path
import json
import hashlib
import sys
import g17_sandbox as b

OUT=Path("output/g19")
ARMS=["direct","state","prompt","plan","dependency"]
RULE=b.PROMPT+"""
Before enabling a service, if both low battery status tools are available, check
low battery mode when unknown, turn it off if active, then enable the requested
service. If a status is already known, reuse it. Avoid redundant writes."""
PLANNER=RULE+"""
For this preliminary call only, return {"plan":["tool_name",...]} listing
available tools in intended order, including conditional prerequisites when
needed. No execution, answers, explanations or arguments in this step."""
ACT=RULE+"""
The plan lists possible tools in order. Execute one action at a time, skipping
unnecessary steps based on observations. Reply when done."""
def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class Agent(b.Agent):
    def __init__(self,arm,api):
        super().__init__("state" if arm in ("plan","prompt") else arm)
        self.strategy=arm
        self.api=api
        self.plan=None
        self.keys=[]

    def step(self,prompt,obs):
        key=hashlib.sha256(json.dumps([b.MODEL,prompt,obs],sort_keys=True).encode()).hexdigest()
        self.keys.append(key)
        path=OUT/"cache"/(key+".json")
        if not path.exists():
            if not self.api:
                raise RuntimeError("Missing G19 response. Use --run for live requests.")
            b.fixed(path,b.ask(self.api,prompt,obs))
        r=json.loads(path.read_text(encoding="utf8"))
        assert r["observation"]==obs and r["model"]==b.MODEL
        self.tokens+=r["usage"]["total_tokens"]
        self.api_calls+=1
        return r["action"]

    def infer(self,obs):
        if self.strategy not in ("prompt","plan"):
            return super().infer(obs)
        if self.strategy=="prompt":
            return self.step(RULE,obs)
        if self.plan is None:
            p=self.step(PLANNER,obs).get("plan")
            self.plan=p if isinstance(p,list) and all(t in obs["tools"] for t in p) else []
        return self.step(ACT,dict(obs,plan=self.plan))


def main():
    scenarios={**b.named_single_tool_call_scenarios(b.ToolBackend.DEFAULT),
               **b.named_multiple_tool_call_scenarios(b.ToolBackend.DEFAULT)}
    (OUT/"cache").mkdir(parents=True,exist_ok=True)
    prior=json.loads((b.OUT/"traces.json").read_text(encoding="utf8"))
    b.fixed(OUT/"plan.json",dict(arms=ARMS,model=b.MODEL,names=b.NAMES,rule=RULE,
            planner=PLANNER,actor=ACT,limit=8,source=digest(b.OUT/"traces.json"),
            scripts={str(p):digest(p) for p in [Path("tools/g19_sandbox.py"),Path("tools/g17_sandbox.py")]},
            criteria="G17 scoring incl. pre-answer milestones. Plan call counts against 8. Invalid plan becomes empty."))
    api=b.client() if "--run" in sys.argv else None
    rows=[]
    for name in b.NAMES:
        for arm in ARMS:
            agent=Agent(arm,api)
            scenario=scenarios[name]
            ctx=scenario.play({b.R.AGENT:agent,b.R.EXECUTION_ENVIRONMENT:b.ExecutionEnvironment()},name)
            res=scenario.evaluation.evaluate(ctx,scenario.max_messages)
            scores=[float(v[1]) for v in res.milestone_mapping.values()]
            if not name.startswith("get_"):
                assert len(scores) in (2,3)
            assert agent.api_calls<=8
            row=dict(name=name,arm=arm,similarity=res.similarity,minefield=res.minefield_similarity,
                     calls=agent.api_calls,tokens=agent.tokens,errors=agent.failed,
                     guarded=agent.guard,trace=agent.trace,turns=res.turn_count)
            if arm in b.ARMS:
                assert row==next(x for x in prior if x["name"]==name and x["arm"]==arm)
            row.update(milestones=scores,write_ok=None if name.startswith("get_") else min(scores[:-1])>=.999999,
                       tools=sum("executed" in t for t in agent.trace),plan=agent.plan,keys=agent.keys)
            rows.append(row)
        print(name, [round(t["similarity"],3) for t in rows[-len(ARMS):]],flush=True)
    summary={}
    for arm in ARMS:
        group=[t for t in rows if t["arm"]==arm]
        summary[arm]=dict(n=len(group),similarity=sum(t["similarity"] for t in group)/len(group),
                          write_ok=sum(t["write_ok"] is True for t in group),
                          **{k:sum(t[k] for t in group) for k in ("calls","tools","errors","guarded","tokens")})
    b.fixed(OUT/"traces.json",rows)
    b.fixed(OUT/"summary.json",summary)
    print(summary)


if __name__=="__main__":
    main()
