"""One configurable Responses tool-call adapter; no credentials are persisted."""
from __future__ import annotations
import json
import os


class APIController:
    def __init__(self):
        from openai import OpenAI
        key = os.environ.get("SCORE_PARTS_API_KEY") or os.environ.get("OPENAI_API_KEY")
        self.model = os.environ.get("SCORE_PARTS_MODEL") or os.environ.get("OPENAI_MODEL")
        if not key or not self.model:
            raise ValueError("Set SCORE_PARTS_API_KEY and SCORE_PARTS_MODEL (or OPENAI_API_KEY/OPENAI_MODEL)")
        self.client = OpenAI(api_key=key, base_url=os.environ.get("SCORE_PARTS_BASE_URL") or None,
                             timeout=60, max_retries=0)
        self.reasoning_effort = os.environ.get("SCORE_PARTS_REASONING_EFFORT")
        if self.reasoning_effort not in {None, "none", "minimal", "low", "medium", "high", "xhigh", "max"}:
            raise ValueError("Unsupported SCORE_PARTS_REASONING_EFFORT")
        self.configuration = {"protocol": "responses", "base_url": str(self.client.base_url),
                              "model": self.model, "reasoning_effort": self.reasoning_effort,
                              "store": False}
        self.last_usage = None
        self.last_response_meta = None

    def next_action(self, history, tools, max_output_tokens):
        self.last_usage = None
        self.last_response_meta = None
        options = {"reasoning": {"effort": self.reasoning_effort}} if self.reasoning_effort is not None else {}
        response = self.client.responses.create(
            model=self.model, store=False, **options, tools=tools, tool_choice="required", parallel_tool_calls=False,
            max_output_tokens=max_output_tokens,
            input=[{"role": "system", "content": history[0]["system"]},
                   {"role": "user", "content": json.dumps(history[1:], ensure_ascii=False)}])
        usage = response.usage
        if usage is None:
            raise RuntimeError("Provider returned no usage; cannot enforce token budget")
        details = getattr(usage, "input_tokens_details", None)
        self.last_usage = {"tokens_in": usage.input_tokens, "tokens_out": usage.output_tokens,
                           "cache_read": getattr(details, "cached_tokens", None), "cache_write": None}
        calls = [item for item in response.output if item.type == "function_call"]
        if not calls:
            raise ValueError("Expected a function call")
        # Some compatible endpoints ignore parallel_tool_calls=False. Execute just
        # the first proposal; the runtime replans against its resulting observation.
        self.last_response_meta = {"proposed_tools": [call.name for call in calls],
                                   "unexecuted_tools": [call.name for call in calls[1:]]}
        return {"tool": calls[0].name, "arguments": json.loads(calls[0].arguments)}
