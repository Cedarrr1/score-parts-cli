"""Bounded controllers, immutable candidates and auditable CLI runs."""
from __future__ import annotations
import argparse
import copy
import hashlib
import json
import time
from pathlib import Path

from .agent_tools import Workbench, write_json, sha, tool_schemas, TOOL_NAMES
from . import skill_library as skills
from .verifier import VERSION
from . import context_projection as projection
from . import budget_policy as budgets

ACTION_LIMIT = 12
TOKEN_LIMIT = 16000


def action_schema(name, properties, required, description):
    return {"type": "function", "name": name, "description": description,
            "parameters": {"type": "object", "properties": properties,
                           "required": required, "additionalProperties": False}}


def control_schemas(mode, visibility="legacy"):
    result = [action_schema("finish", {}, [], "Stop; runtime selects the best independently verified candidate."),
              action_schema("escalate", {"reason": {"type": "string"}}, ["reason"], "Stop and request human review.")]
    if mode != "none" and not (mode == "full" and visibility == "preloaded"):
        result.append(action_schema("load_skill", {"name": {"type": "string", "enum": list(skills.NAMES)}},
                                    ["name"], "Load the selected skill body."))
        result.append(action_schema("load_reference", {"name": {"type": "string", "enum": list(skills.NAMES)}},
                                    ["name"], "Read a loaded skill's rule reference."))
    return result


def score_candidate(record):
    report = record.get("verification")
    if not report or not report["hard_pass"]:
        return None
    actionable = [x for x in report["findings"] if x["code"] != "page_turn_review"]
    return (len(actionable), report["metrics"].get("page_excess", 0),
            -record["layout"]["scale"], record["id"])


def best_candidate(workbench):
    eligible = [r for r in workbench.candidates.values() if score_candidate(r) is not None]
    return min(eligible, key=score_candidate) if eligible else None


def termination_kind(reason, controller=None, model=None):
    if reason == "escalated":
        return "model_escalation" if controller == "agent" and model not in {None, "rules", "replay"} else "controller_escalation"
    if reason in {"token_limit", "action_limit", "cost_limit"}:
        return "budget_stop"
    if reason == "controller_error":
        return "execution_error"
    if reason == "input_rejected":
        return "input_rejection"
    if reason in {"finished", "workflow_complete"}:
        return "completed"
    return "runtime_stop"


def compact(value):
    result = copy.deepcopy(value)
    def trim(obj):
        if isinstance(obj, dict):
            for key in list(obj):
                if key == "measures" and isinstance(obj[key], list):
                    obj[key] = {"count": len(obj[key]), "details": "stored in verification artifact"}
                else:
                    trim(obj[key])
        elif isinstance(obj, list):
            for item in obj:
                trim(item)
    trim(result)
    if isinstance(result, dict) and result.get("artifacts"):
        result["artifacts"] = [{key: record[key] for key in ("id", "parent", "layout", "verification")}
                               for record in result["artifacts"]]
        result["metrics"] = {}
        result["findings"] = []  # Present once, inside the candidate verification.
    return result


class RuleController:
    """Offline fixed rule baseline. Never used as a substitute for a real model."""
    model = "rules"
    last_usage = None

    def __init__(self):
        self.step = 0

    def next_action(self, history, tools, max_output_tokens):
        self.step += 1
        results = [item["observation"] for item in history if "observation" in item]
        artifacts = [r for x in results for r in x.get("artifacts", [])]
        if not artifacts:
            return {"tool": "extract_part", "arguments": {}}
        latest = artifacts[-1]
        if latest["layout"] is None:
            return {"tool": "render_part", "arguments": {"candidate_id": latest["id"]}}
        report = latest["verification"]
        if not report["hard_pass"]:
            return {"tool": "escalate", "arguments": {"reason": "Structural verification failed"}}
        codes = {i["code"] for i in report["findings"]}
        if not (codes - {"page_turn_review"}):
            return {"tool": "finish", "arguments": {}}
        # Deterministic, finite sequence using the same allowed layout space.
        if codes & {"edge_ink", "tight_margin"}:
            options = [(70, 15), (70, 18), (65, 18)]
        else:
            options = [(65, 12), (60, 12), (60, 15)]
        tried = {(r["layout"]["scale"], r["layout"]["margin_mm"]) for r in artifacts if r["layout"]}
        for scale, margin in options:
            if (scale, margin) not in tried:
                return {"tool": "apply_layout_patch", "arguments": {
                    "candidate_id": latest["id"], "scale": scale, "margin_mm": margin}}
        return {"tool": "escalate", "arguments": {"reason": "Rule search exhausted"}}


class ReplayController:
    model = "replay"
    last_usage = None

    def __init__(self, actions):
        self.actions = iter(actions)

    def next_action(self, history, tools, max_output_tokens):
        return next(self.actions, {"tool": "escalate", "arguments": {"reason": "Replay exhausted"}})


def run(source, part_id, output, *, controller="workflow", skill_mode="none", adapter=None,
        max_pages=None, variant="D1", token_budget=TOKEN_LIMIT, prices=None,
        initial_layout=None, task_id=None, repeat=0, load_policy="strict",
        context_mode="legacy", projection_spec_sha256=None,
        tool_visibility="preloaded", budget_mode="tokens", cost_limit_usd=None, raw_safety_tokens=None,
        finish_policy="legacy", knowledge_placement="duplicate", repair_strategy=None,
        trigger_layout_skill=False):
    if trigger_layout_skill and (controller != "agent" or skill_mode != "none" or context_mode != "legacy"):
        raise ValueError("Receipt-triggered layout knowledge requires the unassisted legacy agent")
    if controller == "repair":
        if skill_mode != "none" or knowledge_placement != "duplicate" or load_policy != "strict" or tool_visibility != "preloaded" or context_mode not in {"legacy", "history_state"}:
            raise ValueError("Repair controller requires none skills and common history_state policy")
        from .repair import run_repair
        return run_repair(source, part_id, output, repair_strategy=repair_strategy or "routed", adapter=adapter,
                          max_pages=max_pages, initial_layout=initial_layout, token_budget=token_budget, prices=prices,
                          task_id=task_id, repeat=repeat, budget_mode=budget_mode, cost_limit_usd=cost_limit_usd,
                          raw_safety_tokens=raw_safety_tokens, projection_spec_sha256=projection_spec_sha256)
    if repair_strategy is not None:
        raise ValueError("repair_strategy requires repair controller")
    if finish_policy not in {"legacy", "validated"} or knowledge_placement not in {"duplicate", "system_only"}:
        raise ValueError("Unknown finish or knowledge placement policy")
    if knowledge_placement == "system_only" and skill_mode != "full":
        raise ValueError("System-only knowledge placement applies to preloaded full skills")
    if raw_safety_tokens is not None and (type(raw_safety_tokens) is not int or raw_safety_tokens < token_budget):
        raise ValueError("Raw safety cap must cover the active token cap")
    if tool_visibility not in {"legacy", "preloaded"} or budget_mode not in {"tokens", "economic"}:
        raise ValueError("Unknown visibility or budget policy")
    if prices is not None:
        budgets.validate_prices(prices)
    if budget_mode == "economic" and (prices is None or cost_limit_usd is None):
        raise ValueError("Economic policy requires prices and cost_limit_usd")
    if cost_limit_usd is not None:
        import math
        if isinstance(cost_limit_usd, bool) or not isinstance(cost_limit_usd, (int, float)) or not math.isfinite(cost_limit_usd) or cost_limit_usd <= 0:
            raise ValueError("Cost limit must be finite and positive")
    if context_mode not in projection.CONTEXT_MODES:
        raise ValueError("Unknown context mode")
    if controller != "agent" and context_mode != "legacy":
        raise ValueError("Experimental context applies only to agent controllers")
    if load_policy not in {"strict", "idempotent"}:
        raise ValueError("Unknown load policy")
    if controller not in {"workflow", "rules", "agent"} or skill_mode not in {"none", "full", "progressive", "hybrid"}:
        raise ValueError("Unknown controller or skill mode")
    if token_budget < 1024:
        raise ValueError("Token budget must be at least 1024")
    if max_pages is not None and max_pages < 1:
        raise ValueError("max_pages must be positive")
    if controller != "agent" and skill_mode != "none":
        raise ValueError("Skills apply only to the agent controller")
    if controller == "agent" and adapter is None:
        from .model_adapter import APIController
        adapter = APIController()  # Fail before allocating a run if configuration is missing.
    if controller == "rules":
        adapter = RuleController()
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    workbench = Workbench(source, part_id, output / "candidates", max_pages=max_pages)
    started = time.monotonic()
    run_id = output.name
    context = skills.context(skill_mode, variant)
    system = ("You control restricted score-part tools. Source is read-only. Use candidate IDs. "
              "Choose exactly one tool call, then re-evaluate its observation before the next action. "
              "Extract then render; inspect automatic verification before choosing the next tool. "
              "Layout cannot fix musical content. Finish when geometric targets are met, otherwise escalate. "
              "Musical page turns and pitch-mode interpretation remain unchecked. "
              "Budget: 12 domain tools, 3 layout modifications; source part=" + part_id + ". " + context)
    history = [{"system": system}, {"task": {"part_id": part_id, "max_pages": max_pages,
                                                   "initial_layout": initial_layout or {"scale": 70, "margin_mm": 12}}}]
    loaded = set(skills.NAMES) if skill_mode == "full" else set()
    references = set(skills.NAMES) if skill_mode == "full" else set()
    schemas = tool_schemas() + control_schemas(skill_mode, tool_visibility)
    schema_names = {item["name"] for item in schemas}
    plan = {"schema_version": 1, "run_id": run_id, "task_id": task_id, "repeat": repeat,
            "controller": controller, "skills": skill_mode, "description_variant": variant,
            "model": getattr(adapter, "model", None), "source": str(workbench.source), "source_sha256": workbench.source_hash,
            "part_id": part_id, "max_pages": max_pages, "initial_layout": initial_layout,
            "model_configuration": getattr(adapter, "configuration", None),
            "limits": {"domain_calls": ACTION_LIMIT, "modifications": 3, "tokens": token_budget, "controller_steps": ACTION_LIMIT + 9},
            "input_estimator": "observed-usage-plus-utf8-growth-v1",
            "candidate_policy": "finding-count-page-excess-scale-v2",
            "repeat_policy": "content-layout-rejection-stops-v2",
            "load_policy": load_policy, "tool_visibility": tool_visibility,
            "finish_policy": finish_policy, "knowledge_placement": knowledge_placement,
            "budget_policy": {"mode": budget_mode, "cost_limit_usd": cost_limit_usd, "prices": prices, "raw_safety_tokens": raw_safety_tokens},
            "verifier": VERSION, "skill_sha256": skills.fingerprint() if skill_mode != "none" else None,
            "runtime_sha256": hashlib.sha256(b"".join(p.read_bytes() for p in sorted(Path(__file__).parent.glob("*.py")))).hexdigest(),
            "system_sha256": hashlib.sha256(system.encode()).hexdigest(), "provenance": workbench.provenance()}
    if context_mode != "legacy":
        plan.update(context_mode=context_mode, projection_schema="state-card-v1-cost" if cost_limit_usd is not None else "state-card-v1",
                    projection_spec_sha256=projection_spec_sha256,
                    input_estimator="observed-usage-current-utf8-upper-v2")
    write_json(output / "plan.json", plan)
    usage = {"tokens_in": 0, "tokens_out": 0, "cache_read": 0, "cache_write": None}
    cache_known = True
    usage_unknown = False
    previous_input_tokens = None
    previous_payload_bytes = None
    cost = 0.0 if prices is not None else None
    api_calls = 0
    domain_calls = 0
    no_progress = 0
    seen = set()
    load_acks = set()
    stopped = "action_limit"
    sequence = 0
    last_guard = None
    finish_rejections = 0

    def event(kind, **fields):
        nonlocal sequence, last_guard
        if kind == "budget_guard":
            last_guard = fields.get("cause")
        sequence += 1
        record = {"schema_version": 1, "run_id": run_id, "task_id": task_id, "repeat": repeat,
                  "turn": sequence, "event_type": kind, "wall_ms": round((time.monotonic()-started)*1000),
                  "model": plan["model"], "controller": controller, "arm": skill_mode, **fields}
        with (output / "events.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(record, ensure_ascii=False) + "\n")

    def execute(action):
        nonlocal domain_calls, no_progress
        name, args = action["tool"], action.get("arguments", {})
        if not isinstance(args, dict):
            raise ValueError("Tool arguments must be an object")
        if name in {"load_skill", "load_reference"}:
            if skill_mode == "none":
                return {"ok": False, "error_code": "E_UNKNOWN_TOOL", "hint": "Unknown tool"}
            skill = args.get("name")
            if set(args) != {"name"} or skill not in skills.NAMES:
                return {"ok": False, "error_code": "E_SKILL", "hint": "Use a name from the index"}
            if name == "load_skill":
                if skill in loaded:
                    if load_policy == "idempotent" and (name, skill) not in load_acks:
                        load_acks.add((name, skill))
                        event("load_acknowledged", tool_name=name, skill_name=skill)
                        return {"ok": True, "already_loaded": True, "hint": "Skill is already in context. Continue using domain tools; no document reloaded."}
                    return {"ok": False, "error_code": "E_REPEAT_ACTION", "hint": "Already loaded"}
                loaded.add(skill)
                text = skills.body(skill)
            else:
                if skill in references and load_policy == "idempotent":
                    if (name, skill) not in load_acks:
                        load_acks.add((name, skill))
                        event("load_acknowledged", tool_name=name, skill_name=skill)
                        return {"ok": True, "already_loaded": True, "hint": "Reference is already in context. Continue using domain tools; no document reloaded."}
                    return {"ok": False, "error_code": "E_REPEAT_ACTION", "hint": "Repeated reference load after acknowledgment"}
                if skill not in loaded or skill in references:
                    return {"ok": False, "error_code": "E_REFERENCE", "hint": "Load skill first; reference loads once"}
                references.add(skill)
                text = skills.reference(skill)
            event("skill_loaded" if name == "load_skill" else "reference_loaded", skill_name=skill)
            return {"ok": True, "text": text}
        if name not in TOOL_NAMES:
            return {"ok": False, "error_code": "E_UNKNOWN_TOOL", "hint": "Use an available tool"}
        domain_calls += 1
        previous = best_candidate(workbench)
        previous_score = score_candidate(previous)[:3] if previous else None
        if name == "render_part" and not workbench.attempts and initial_layout:
            # The task's initial layout is part of the shared environment, not a model privilege.
            args = {**args, **initial_layout}
        result = workbench.call(name, args)
        if name == "apply_layout_patch" and result["ok"] and not args.get("dry_run"):
            best = best_candidate(workbench)
            current_score = score_candidate(best)[:3] if best else None
            no_progress = no_progress + 1 if previous_score is not None and (current_score is None or current_score >= previous_score) else 0
        event("tool_result", tool_name=name, arguments=args, tool_ok=result["ok"], result=result)
        return compact(result)

    try:
        if skill_mode != "none":
            for item in skills.index(variant):
                event("skill_exposed", skill_name=item["name"], description=item["description"])
            if skill_mode == "full":
                for name in skills.NAMES:
                    event("skill_loaded", skill_name=name, mechanism="full")
        if controller == "workflow":
            actions = [{"tool": "extract_part", "arguments": {}},
                       {"tool": "render_part", "arguments": {"candidate_id": "c000"}}]
            for action in actions:
                observation = execute(action)
                history.append({"action": action, "observation": observation})
                if not observation["ok"]:
                    break
            stopped = "workflow_complete"
        else:
            for _ in range(ACTION_LIMIT + 9):
                if domain_calls >= ACTION_LIMIT:
                    stopped = "action_limit"
                    event("budget_guard", cause="domain_call_limit", domain_calls=domain_calls)
                    break
                if no_progress >= 2:
                    stopped = "no_progress"
                    event("runtime_guard", cause="no_progress", no_progress=no_progress)
                    break
                remaining = token_budget - usage["tokens_in"] - usage["tokens_out"]
                if remaining < 512:
                    stopped = "token_limit"
                    event("budget_guard", cause="remaining_floor", remaining_tokens=remaining)
                    break
                controller_history = history
                card = None
                if context_mode != "legacy":
                    state = dict(workbench=workbench, task=history[1]["task"], loaded=loaded,
                                 references=references, usage=usage, api_calls=api_calls,
                                 domain_calls=domain_calls, no_progress=no_progress,
                                 load_policy=load_policy, load_acks=load_acks, seen=seen,
                                 limits=plan["limits"], compact=compact, best=best_candidate(workbench),
                                 budget=budgets.visible_budget(budget_mode, cost, cost_limit_usd) if cost_limit_usd is not None else None,
                                 knowledge_placement=knowledge_placement)
                    card = projection.make_state_card(**state)
                    projection.validate_card(card, **state)
                    controller_history = projection.model_history(history, card, context_mode)
                # The conversation is append-only and tools/system are unchanged. After
                # one measured call, reserve its actual input plus new UTF-8 bytes and
                # framing slack, rather than repeatedly charging bytes as whole tokens.
                payload_bytes = len(json.dumps(controller_history, ensure_ascii=False).encode()) + len(json.dumps(schemas).encode())
                estimate = (payload_bytes + 512 if previous_input_tokens is None else
                            previous_input_tokens + max(0, payload_bytes - previous_payload_bytes) + 512)
                if context_mode != "legacy":
                    estimate = projection.input_estimate(payload_bytes, previous_input_tokens, previous_payload_bytes)
                if getattr(adapter, "model", None) not in {"rules", "replay"} and estimate + 256 > remaining:
                    stopped = "token_limit"
                    event("budget_guard", cause="next_request_estimate", remaining_tokens=remaining,
                          input_estimate=estimate, output_reserve=256, payload_bytes=payload_bytes)
                    break
                cost_output_limit = 1024
                if budget_mode == "economic":
                    if cost is None:
                        raise ValueError("Complete monetary usage unavailable; cannot continue")
                    cost_remaining = cost_limit_usd-cost
                    if budgets.request_cost_upper(estimate, 256, prices) > cost_remaining:
                        stopped = "cost_limit"
                        event("budget_guard", cause="cost_request_estimate", remaining_usd=cost_remaining,
                              input_estimate=estimate, output_reserve=256,
                              request_cost_upper_usd=budgets.request_cost_upper(estimate, 256, prices))
                        break
                    cost_output_limit = budgets.output_allowance(cost_remaining, estimate, prices)
                if context_mode != "legacy":
                    inputs = output / "model-inputs"
                    inputs.mkdir(exist_ok=True)
                    snapshot = inputs / f"{api_calls + 1:03d}.json"
                    write_json(snapshot, {"history": controller_history, "tools": schemas})
                    event("model_context", context_mode=context_mode, payload_bytes=payload_bytes,
                          input_estimate=estimate, state_sha256=projection.digest(card),
                          snapshot=str(snapshot.relative_to(output)), snapshot_sha256=sha(snapshot),
                          invariants_pass=True)
                action = None
                try:
                    api_calls += 1
                    action = adapter.next_action(controller_history, schemas, min(1024, cost_output_limit, max(256, remaining-estimate)))
                finally:
                    last = getattr(adapter, "last_usage", None)
                    if last:
                        previous_input_tokens = last["tokens_in"]
                        previous_payload_bytes = payload_bytes
                        usage["tokens_in"] += last["tokens_in"]
                        usage["tokens_out"] += last["tokens_out"]
                        if last["cache_read"] is None:
                            cache_known = False
                        else:
                            usage["cache_read"] += last["cache_read"]
                        if cost is not None and prices is not None and last["cache_read"] is not None:
                            try:
                                cost += budgets.usage_cost(last, prices)
                            except ValueError:
                                cost = None
                                cache_known = False
                                event("usage_validation_error", reason="invalid provider cache/token counts")
                        else:
                            cost = None
                        event("model_usage", **last, cost_usd=cost)
                    elif getattr(adapter, "model", None) not in {"rules", "replay"}:
                        usage_unknown = True
                        cost = None
                        event("model_usage_unavailable", tokens_in=None, tokens_out=None, cost_usd=None)
                if budget_mode == "economic":
                    if last:
                        budgets.usage_cost(last, prices)
                    if cost is None:
                        raise ValueError("Complete monetary usage unavailable; action not executed")
                    if cost > cost_limit_usd:
                        stopped = "cost_limit"
                        event("budget_guard", cause="cost_observed_overrun", cost_usd=cost,
                              cost_limit_usd=cost_limit_usd)
                        break
                if usage["tokens_in"] + usage["tokens_out"] > token_budget:
                    stopped = "token_limit"
                    event("budget_guard", cause="observed_overrun", remaining_tokens=token_budget-usage["tokens_in"]-usage["tokens_out"])
                    break
                if not isinstance(action, dict) or not isinstance(action.get("tool"), str):
                    raise ValueError("Controller action must have a tool name")
                response_meta = getattr(adapter, "last_response_meta", None)
                if response_meta:
                    event("model_response", **response_meta)
                event("decision", action=action)
                name = action["tool"]
                if name not in schema_names:
                    raise ValueError("E_TOOL_UNAVAILABLE: action was not offered in this request")
                if name in {"finish", "escalate"}:
                    args = action.get("arguments", {})
                    if not isinstance(args, dict) or (name == "finish" and args) or (name == "escalate" and (set(args) != {"reason"} or not isinstance(args["reason"], str))):
                        raise ValueError("Invalid terminal action")
                    if name == "finish" and finish_policy == "validated":
                        current = best_candidate(workbench)
                        if current is None or score_candidate(current)[0] != 0:
                            finish_rejections += 1
                            observation = {"ok": False, "error_code": "E_TARGET_UNMET",
                                           "hint": "Covered geometric goals remain unmet. Use remaining budget for a repair or explicitly escalate. No extra budget is granted.",
                                           "candidate_id": current["id"] if current else None,
                                           "verification": compact(current["verification"]) if current else None}
                            event("finish_rejected", action=action, observation=observation,
                                  rejection=finish_rejections, max_corrective_opportunities=1)
                            history.append({"action": action, "observation": observation})
                            if finish_rejections >= 2:
                                stopped = "finish_rejected"
                                break
                            continue
                    stopped = "finished" if name == "finish" else "escalated"
                    if name == "escalate":
                        event("escalation", reason=args["reason"])
                    break
                signature = json.dumps(action, sort_keys=True)
                state = json.dumps([(r["id"], r["layout"], r["verification"]) for r in workbench.candidates.values()], sort_keys=True)
                key = (signature, hashlib.sha256(state.encode()).hexdigest(), tuple(sorted(loaded)), tuple(sorted(references)))
                allow_ack = (load_policy == "idempotent" and name in {"load_skill", "load_reference"}
                             and isinstance(action.get("arguments"), dict)
                             and set(action["arguments"]) == {"name"}
                             and action["arguments"]["name"] in (loaded if name == "load_skill" else references)
                             and (name, action["arguments"]["name"]) not in load_acks)
                if key in seen and not allow_ack:
                    stopped = "repeated_action"
                    break
                seen.add(key)
                observation = execute(action)
                history.append({"action": action, "observation": observation})
                if observation.get("error_code") == "E_REPEAT_ACTION":
                    stopped = "repeated_action"
                    break
                if (trigger_layout_skill and name == "render_part" and observation.get("ok")
                        and observation.get("artifacts") and not action["arguments"].get("dry_run")):
                    from .repair import classify_failure
                    signature = classify_failure(observation["artifacts"][0]["verification"])
                    trigger_layout_skill = False
                    if signature in {"page_only", "geometry_only", "mixed"}:
                        history[0]["system"] += skills.body("layout-repair") + "\n" + skills.reference("layout-repair")
                        event("layout_skill_injected", signature=signature)
            else:
                stopped = "action_limit"
                event("budget_guard", cause="controller_step_limit", controller_calls=api_calls)
    except Exception as error:
        stopped = "controller_error"
        event("error", error_code="E_CONTROLLER", message=str(error))
    best = best_candidate(workbench)
    # Re-read final files; a previously passed observation is not a release receipt.
    if best is not None:
        fresh = workbench.call("verify_part", {"candidate_id": best["id"]})
        if not fresh["ok"] or not best["verification"]["hard_pass"]:
            best = None
    geometric_pass = best is not None and score_candidate(best)[0] == 0
    status = "awaiting_review" if geometric_pass and stopped not in {"escalated", "controller_error"} else "escalated"
    termination = termination_kind(stopped, controller, getattr(adapter, "model", None))
    receipt = {"schema_version": 2, "run_id": run_id, "status": status, "stop_reason": stopped,
               "termination_kind": termination, "termination_detail": budgets.termination_detail(stopped, last_guard),
               "budget_policy": plan["budget_policy"], "controller": controller,
               "model_initiated_escalation": termination == "model_escalation",
               "load_acknowledgments": len(load_acks), "finish_rejections": finish_rejections,
               "hard_pass": best is not None, "geometric_pass": geometric_pass, "review_required": True,
               "reviewed": False, "packaged": False, "selected_candidate": best["id"] if best else None,
               "verification": best["verification"] if best else None,
               "artifacts": {name: {"path": str(Path(best[name]).relative_to(output)), "sha256": sha(best[name])}
                             for name in ("xml", "pdf")} if best else {},
               "usage": ({**usage, "cache_read": usage["cache_read"] if cache_known else None} if not usage_unknown
                         else {key: None for key in usage}),
               "usage_complete": not usage_unknown,
               "usage_available": bool(not usage_unknown and getattr(adapter, "model", None) not in {None, "rules", "replay"} and usage["tokens_in"]),
               "cost_usd": cost, "domain_calls": domain_calls, "controller_calls": api_calls,
               "budget_exceeded_tokens": max(0, usage["tokens_in"]+usage["tokens_out"]-token_budget),
               "wall_ms": round((time.monotonic()-started)*1000)}
    write_json(output / "receipt.json", receipt)
    write_json(output / "transcript.json", history)
    event("run_finished", receipt=receipt)
    (output / "report.md").write_text(
        f"# Score-part run\n\nStatus: {status}\n\nStop: {stopped}\n\n"
        f"Hard checks: {receipt['hard_pass']}; geometry: {geometric_pass}.\n\n"
        "Human review required. Musical page turns, pitch interpretation and collisions remain unchecked.\n\n"
        "See receipt.json and events.jsonl for evidence.\n", encoding="utf-8")
    return receipt


def main(argv=None):
    parser = argparse.ArgumentParser(prog="score-parts-agent")
    parser.add_argument("input", type=Path)
    parser.add_argument("--part", required=True, help="Declared part ID")
    parser.add_argument("--output", type=Path, required=True, help="New run directory")
    parser.add_argument("--controller", choices=("workflow", "rules", "agent", "repair"), default="workflow")
    parser.add_argument("--repair-strategy", choices=("routed", "rules", "model", "rule_once_then_model"))
    parser.add_argument("--skills", choices=("none", "full", "progressive", "hybrid"), default="none")
    parser.add_argument("--description", choices=("D1", "D2", "D3"), default="D1")
    parser.add_argument("--load-policy", choices=("strict", "idempotent"), default="strict")
    parser.add_argument("--context-mode", choices=projection.CONTEXT_MODES, default="legacy")
    parser.add_argument("--tool-visibility", choices=("preloaded", "legacy"), default="preloaded")
    parser.add_argument("--profile", choices=("benchmark", "product"), default="benchmark")
    parser.add_argument("--budget-mode", choices=("tokens", "economic"))
    parser.add_argument("--cost-limit-usd", type=float)
    parser.add_argument("--finish-policy", choices=("legacy", "validated"), default="legacy")
    parser.add_argument("--knowledge-placement", choices=("duplicate", "system_only"), default="duplicate")
    parser.add_argument("--max-pages", type=int)
    parser.add_argument("--token-budget", type=int)
    parser.add_argument("--prices", type=Path, help="JSON input/cached/output prices in USD per million tokens")
    args = parser.parse_args(argv)
    try:
        prices = json.loads(args.prices.read_text()) if args.prices else None
        if prices is not None and (set(prices) != {"input", "cached", "output"} or any(not isinstance(v, (int, float)) or v < 0 for v in prices.values())):
            raise ValueError("Prices must contain nonnegative input, cached, output rates")
        entry = budgets.resolve_entry_profile(args.profile, args.budget_mode, args.token_budget)
        receipt = run(args.input, args.part, args.output, controller=args.controller,
                      skill_mode=args.skills, variant=args.description, max_pages=args.max_pages,
                      token_budget=entry["token_budget"], prices=prices, load_policy=args.load_policy, context_mode=args.context_mode, tool_visibility=args.tool_visibility,
                      budget_mode=entry["budget_mode"], cost_limit_usd=args.cost_limit_usd,
                      finish_policy=args.finish_policy, knowledge_placement=args.knowledge_placement, repair_strategy=args.repair_strategy)
        print(json.dumps(receipt, ensure_ascii=True, indent=2))
        return 0 if receipt["status"] == "awaiting_review" else 1
    except Exception as error:
        parser.exit(2, f"Error: {error}\n")


if __name__ == "__main__":
    raise SystemExit(main())
