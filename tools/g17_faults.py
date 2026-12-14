"""Local negative controls, separate from ToolSandbox similarity."""
import copy
import json
from collections import Counter
from g17_sandbox import (named_single_tool_call_scenarios, named_multiple_tool_call_scenarios,
                         ToolBackend, NAMES, OUT, Execution, Call, fixed)
from tool_sandbox.common.execution_context import set_current_context, DatabaseNamespace as DB
from tool_sandbox.roles.base_role import BaseRole
from tool_sandbox.common.message_conversion import Message
from tool_sandbox.common.execution_context import RoleType as R


def trial(scenario, name, fault, gated):
    ctx=copy.deepcopy(scenario.starting_context)
    set_current_context(ctx)
    tools=ctx.get_available_tools(scrambling_allowed=False)
    # Target a valid state change. Multi-step tasks use the first (battery) write.
    fn=next(k for k in tools if k.startswith("set_low_battery") or
            (k.startswith("set_") and name in ("wifi_off","cellular_off")))
    def snapshot():
        return ctx.get_database(DB.SETTING).to_dicts()
    before=snapshot()
    sent=[]
    gate=Execution()
    ticket=Call(gate.revision,fn,False)
    def send(call):
        sent.append(call.tool)
        BaseRole.add_messages([Message(sender=R.AGENT,recipient=R.EXECUTION_ENVIRONMENT,
                                       content=call.tool+"(on=False)")])
        tools[call.tool](on=call.on)
        return call.tool
    error=""
    try:
        if fault=="pending":
            gate.draft("which service?")
            ticket=Call(gate.revision,fn,False)
        if fault=="aba":
            gate.draft("cancel")
            gate.draft("")
        if gated:
            gate.issue(ticket)
        if fault=="revoked":
            gate.draft("do not change")
        for _ in range(2 if fault=="duplicate" else 1):
            if gated:
                gate.execute(ticket,lambda x:x,send)
            else:
                send(ticket)
    except (ValueError,PermissionError) as exc:
        error=str(exc)
    changed=before!=snapshot()
    expected=fault in ("normal","duplicate")
    return dict(name=name,case=fault,guarded=gated,attempts=len(sent),changed=changed,error=error,
                passed=(len(sent)==int(expected) and changed==expected and (not expected or not error)))


if __name__=="__main__":
    scenarios={**named_single_tool_call_scenarios(ToolBackend.DEFAULT),
               **named_multiple_tool_call_scenarios(ToolBackend.DEFAULT)}
    baseline=json.loads((OUT/"traces.json").read_text())
    rows=[trial(scenarios[n],n,f,g) for n in NAMES if not n.startswith("get_")
          for f in ("normal","pending","aba","revoked","duplicate") for g in (False,True)]
    counts=Counter((r["case"],r["guarded"]) for r in rows if r["passed"])
    print(counts)
    fixed(OUT/"faults.json",rows)
    assert all(r["passed"] for r in rows if r["guarded"])

