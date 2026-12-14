"""Offline replay separating state/tool milestones from final-message similarity."""
from g17_sandbox import (NAMES, ARMS, OUT, named_single_tool_call_scenarios,
                         named_multiple_tool_call_scenarios, ToolBackend, R,
                         ExecutionEnvironment, Agent, fixed, json)

scenarios = {**named_single_tool_call_scenarios(ToolBackend.DEFAULT),
             **named_multiple_tool_call_scenarios(ToolBackend.DEFAULT)}
baseline = json.loads((OUT/"traces.json").read_text())
checks = []
for old in baseline:
    name, arm = old["name"], old["arm"]
    agent = Agent(arm)
    scenario = scenarios[name]
    end = scenario.play({R.AGENT:agent, R.EXECUTION_ENVIRONMENT:ExecutionEnvironment()}, name)
    result = scenario.evaluation.evaluate(end,scenario.max_messages)
    assert result.similarity == old["similarity"]
    scores = [float(v[1]) for v in result.milestone_mapping.values()]
    checks.append(dict(name=name,arm=arm,sim=scores,write=not name.startswith("get_")))
summary = {}
for arm in ARMS:
    group = [r for r in checks if r["arm"]==arm and r["write"]]
    assert len(group)==8 and all(len(r["sim"]) in (2,3) for r in group)
    summary[arm] = dict(all_state_milestones=sum(min(r["sim"][:-1])>=.999999 for r in group),
                        n=len(group))
print(summary)
fixed(OUT/"milestones.json",dict(summary=summary,traces=checks))

