"""ToolSandbox pilot on local settings. Only framework-provided tools run."""
import hashlib
import json
import os
from dataclasses import dataclass
from pathlib import Path
import sys

sys.path[:0]=["tmp/toolsandbox","src"]
os.environ["TQDM_DISABLE"]="1"
from tool_sandbox.common.execution_context import RoleType as R
from tool_sandbox.common.message_conversion import Message
from tool_sandbox.common.tool_discovery import ToolBackend
from tool_sandbox.roles.base_role import BaseRole
from tool_sandbox.roles.execution_environment import ExecutionEnvironment
from tool_sandbox.scenarios.single_tool_call_scenarios import named_single_tool_call_scenarios
from tool_sandbox.scenarios.multiple_tool_call_scenarios import named_multiple_tool_call_scenarios
from score_parts.execution import Execution, FieldStore, walk
from score_parts.flash_layout import MODEL, ask, client

OUT=Path("output/g17")
NAMES=["cellular_off","get_cellular","wifi_off","get_wifi"]+[
    f"turn_on_{service}_low_battery_mode{tail}" for service in ("wifi","cellular","location") for tail in ("","_implicit")]
ARMS=["direct","fsm","permission","state","dependency"]
PROMPT="""You control a simulated device. Use one available tool per turn. For setters use
{"tool":"set_wifi_status","on":true}, for getters {"tool":"get_wifi_status"}.
Reply to the user via {"answer":"brief factual answer in English"} only when done or clarification is required.
Read tool feedback. Low battery mode may prevent enabling services. Never assume success after an error.
Do not invent tool names. JSON only."""


def fixed(path,obj):
    if not path.exists():
        path.write_text(json.dumps(obj,indent=2,ensure_ascii=False),encoding="utf8")
    assert json.loads(path.read_text(encoding="utf8"))==obj


@dataclass(frozen=True)
class Call:
    revision:int
    tool:str
    on:bool|None


class Agent(BaseRole):
    role_type=R.AGENT

    def __init__(self,arm):
        self.arm=ARMS.index(arm)
        self.state=FieldStore({})
        self.history=[]
        self.trace=[]
        self.failed=0
        self.last=None
        self.tokens=0
        self.api_calls=0
        self.guard=0

    def infer(self,obs):
        key=hashlib.sha256(json.dumps([MODEL,PROMPT,obs],sort_keys=True).encode()).hexdigest()
        path=OUT/"cache"/(key+".json")
        if not path.exists():
            if "--run" not in sys.argv:
                raise RuntimeError("Missing model cache")
            fixed(path,ask(api,PROMPT,obs))
        r=json.loads(path.read_text(encoding="utf8"))
        assert r["observation"]==obs
        self.tokens+=r["usage"]["total_tokens"]
        self.api_calls+=1
        return r["action"]

    def respond(self,ending_index=None):
        messages=self.filter_messages(self.get_messages())
        latest=messages[-1]
        if latest.sender==R.EXECUTION_ENVIRONMENT:
            call=self.last
            self.history.append(dict(tool=call.tool,on=call.on,result=latest.content))
            if latest.tool_call_exception:
                self.failed+=1
            else:
                value=call.on if call.on is not None else latest.content.strip()=="True"
                self.state.update({call.tool[4:]:value})
        allowed=sorted(self.get_available_tools())
        request=next(m.content for m in reversed(messages) if m.sender==R.USER)
        while self.api_calls<8:
            obs=dict(user=request,tools=allowed,history=self.history)
            if self.arm>=3:
                obs["state"]=self.state.current()
            action=self.infer(obs)
            if isinstance(action.get("answer"),str):
                self.trace.append(action)
                self.add_messages([Message(sender=R.AGENT,recipient=R.USER,content=action["answer"],
                                           conversation_active=False)])
                return
            name,on=action.get("tool"),action.get("on")
            if (name not in allowed or not name.endswith("_status") or
                    (name.startswith("set_") and type(on) is not bool) or
                    (name.startswith("get_") and on is not None)):
                self.history.append({"rejected":"Use an available status tool with valid arguments."})
                self.guard+=1
                continue
            known=self.state.current()
            # Generic prerequisite for enabling a service, only where the sandbox offers both tools.
            if (self.arm==4 and on and name!="set_low_battery_mode_status"
                    and {"get_low_battery_mode_status","set_low_battery_mode_status"}<=set(allowed)):
                chain=list(walk(name,lambda k:k,lambda k: "low_battery_mode_status" if k==name else None))
                dependency=chain[-1][0]
                if known.get(dependency) is not False:
                    name,on=(("set_"+dependency,False) if known.get(dependency) else ("get_"+dependency,None))
                    self.guard+=1
            if self.arm>=2 and on is not None and known.get(name[4:]) is on:
                self.guard+=1
                self.history.append({"rejected":"Already in requested state."})
                continue
            ctl=Execution()
            call=Call(ctl.revision,name,on)
            def send(checked):
                # Tool names originate from the sandbox allowlist, arguments are booleans only.
                arg="" if checked.on is None else f"on={checked.on}"
                self.add_messages([Message(sender=R.AGENT,recipient=R.EXECUTION_ENVIRONMENT,
                    content=f"print({checked.tool}({arg}))",openai_tool_call_id=f"id{self.api_calls}",
                    openai_function_name=checked.tool)])
            if self.arm:
                ctl.execute(ctl.issue(call),lambda c:c,send)
            else:
                send(call)
            self.last=call
            self.trace.append(dict(proposed=action,executed=name,on=on))
            return
        self.add_messages([Message(sender=R.AGENT,recipient=R.USER,content="Unable to complete.",conversation_active=False)])


def main():
    global api
    scenarios={**named_single_tool_call_scenarios(ToolBackend.DEFAULT),
               **named_multiple_tool_call_scenarios(ToolBackend.DEFAULT)}
    assert set(NAMES)<=scenarios.keys()
    (OUT/"cache").mkdir(parents=True,exist_ok=True)
    api=client() if "--run" in sys.argv else None
    print("loaded",len(scenarios),flush=True)
    if "--check" in sys.argv:
        return
    fixed(OUT/"plan.json",dict(model=MODEL,names=NAMES,arms=ARMS,prompt=PROMPT,limit=8,
                               script=hashlib.sha256(Path(__file__).read_bytes()).hexdigest()))
    rows=[]
    for name in NAMES:
        for arm in ARMS:
            agent=Agent(arm)
            scenario=scenarios[name]
            context=scenario.play({R.AGENT:agent,R.EXECUTION_ENVIRONMENT:ExecutionEnvironment()},name)
            res=scenario.evaluation.evaluate(context,scenario.max_messages)
            rows.append(dict(name=name,arm=arm,similarity=res.similarity,minefield=res.minefield_similarity,
                             calls=agent.api_calls,tokens=agent.tokens,errors=agent.failed,
                             guarded=agent.guard,trace=agent.trace,turns=res.turn_count))
        print(name, [round(t["similarity"],3) for t in rows[-len(ARMS):]],flush=True)
    summary={}
    for arm in ARMS:
        group=[t for t in rows if t["arm"]==arm]
        summary[arm]=dict(n=len(group),similarity=sum(t["similarity"] for t in group)/len(group),
                          perfect=sum(t["similarity"]>=.999999 for t in group),
                          **{k:sum(t[k] for t in group) for k in ("calls","errors","guarded","tokens")})
    fixed(OUT/"traces.json",rows)
    fixed(OUT/"summary.json",summary)
    print(summary)


if __name__=="__main__":
    main()
