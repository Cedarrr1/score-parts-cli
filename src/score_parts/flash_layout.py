"""DeepSeek JSON policy shared by local layout experiments."""
import json
import os
import time
from openai import OpenAI

MODEL = os.getenv("DEEPSEEK_MODEL") or "deepseek-flash"
BASE = os.getenv("DEEPSEEK_BASE_URL") or "https://api.deepseek.com"
SCHEMA = """只返回JSON。理解本轮乐谱排版要求。返回 {"tool":"preferences","arguments":{仅含变化字段}}
或 {"tool":"clarify","arguments":{"message":"具体问题"}}。
pages 页数硬上限，preferred_pages 软上限，staff 最小毫米，rest 最短休止秒，
priority 取 均衡、省纸、大谱表、翻页。0取消数值要求。无法表达或条件授权尚未验证则澄清。"""
SKILL = """排版偏好指南
先区分页码和总页数，尽量与最好是软目标。保留未提及的历史限制。
禁止把条件性授权当成立即放宽。保持大小需要已知的谱表高度。
否定一种偏好不能据此猜测另一种。演出、好看、舒服等描述没有可执行指标时先问。
只在用户明确修改时更新相应约束，撤销时恢复被修改前的值。"""


def client():
    key = os.getenv("DEEPSEEK_API_KEY")
    if not key and BASE.rstrip("/") == "https://api.deepseek.com":
        from .deepseek_settings import load_key
        key = load_key()
    if not key:
        raise RuntimeError("DeepSeek key unavailable")
    return OpenAI(api_key=key, base_url=BASE, timeout=45, max_retries=2)


def ask(api, system, observation):
    start = time.monotonic()
    response = api.chat.completions.create(
        model=MODEL, temperature=0, max_tokens=256, response_format={"type":"json_object"},
        extra_body={"thinking":{"type":"disabled"}},
        messages=[dict(role="system", content=system),
                  dict(role="user", content=json.dumps(observation, ensure_ascii=False))])
    raw = response.choices[0].message.content
    try:
        action = json.loads(raw)
    except (ValueError, TypeError):
        action = {}
    return dict(model=response.model, raw=raw, seconds=time.monotonic()-start,
                usage=response.usage.model_dump(), observation=observation,
                action=action if isinstance(action, dict) else {})

