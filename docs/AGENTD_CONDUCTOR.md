# AgentD 编排层（Conductor）

状态：2026-11-30 实现（未提交前工作区）。默认编排器为 NativeConductor；LangGraph 为可选依赖的适配器。
本层只负责“决策循环 + 审批中断 + 可观测性”，不替代 AgentD 网关/会话/回执/回滚（事实源仍是 `session/journal/receipts/rollback`）。

## 1. 结构

```
调用方（桌面/脚本）
   │  goal + policy
   ▼
Conductor（native 或 LangGraph）
   │  decide(goal, tools, observations, step) -> Decision
   ▼
Registry.call(tool, params, session=…, actor="agent")
   │  envelope（ok/result/error/undo/receipt）
   ▼
observation（工具名、ok、摘要/错误、seq、artifact 数）
   │
   └─ 循环直到 finish / step_limit / no_progress / approval_required
```

- `Decision`：`finish`（结束）、`tool`+`params`+`rationale`（调用工具）。
- `ConductorResult`：`ok`、`summary`、`stop_reason`、`steps`、`observations`、`approval_request`、`thread_id`、`error`。
- 停止原因：`finished` / `step_limit` / `no_progress` / `approval_required` / `error`。
- 默认预算：`max_steps=8`、`max_no_progress=2`、`actor="agent"`、观测结果截断 4000 字符。

## 2. 两种实现

| 实现 | 依赖 | 用途 |
| --- | --- | --- |
| `NativeConductor` | 无（仅标准库） | 默认路径、离线、测试、打包基线 |
| `LangGraphConductor` | `orchestrator` extra：`langgraph>=1.0,<2` | 需要图/检查点/中断恢复时；可选导入 |

两者共用 `Decision`、`ConductorPolicy`、`ConductorResult` 与同一套观测逻辑，行为一致到工具序列级别（测试覆盖）。

### Native

```python
from score_parts.agentd.conductor import NativeConductor, ScriptedPolicy

conductor = NativeConductor(registry, session, policy)
result = conductor.run("把第 7 页起点移到第 291 小节")
# 审批：result.stop_reason == "approval_required"
token = approval.issue_token(session.approval_key, scope="adopt_candidate",
                             params=params, actor="agent").token
result = conductor.run(goal, approve=lambda request: token)
```

### LangGraph

```python
from score_parts.agentd.adapters import LangGraphConductor

conductor = LangGraphConductor(registry, session, policy,
                               checkpointer=None)  # 默认 MemorySaver
result = conductor.run(goal)                     # 审批时返回 approval_request
result = conductor.resume(result.thread_id, approval_token=token)
```

- 图：`START → decide →（act | END）→ observe → decide`。
- 审批工具在 `act` 节点用 `interrupt()` 挂起；`resume(thread_id, approval_token=...)` 注入令牌后继续。
- 检查点为内存 `MemorySaver`：只用于同进程中断/恢复，**不是事实源**；进程退出后可从 journal/回执恢复的是 AgentD 本身。


## 2.1 模型策略（OpenAIPolicy）

`src/score_parts/agentd/adapters/openai_policy.py` 实现 `ConductorPolicy`：

```python
from score_parts.agentd.conductor import NativeConductor
from score_parts.agentd.adapters.openai_policy import OpenAIPolicy

policy = OpenAIPolicy.from_env()          # OPENAI_API_KEY / OPENAI_BASE_URL / OPENAI_MODEL
conductor = NativeConductor(registry, session, policy)
result = conductor.run("检查第 1 声部页数，若超过 12 页给出结论")
```

- 默认路由：`https://api.deepseek.com`，模型 `deepseek-flash`；任何 OpenAI 兼容 Responses 客户端都可注入（测试用 Fake）。
- 每轮把 `goal + 工具 schema + 最近 8 条 observation` 作为 JSON 输入；模型必须返回严格 JSON：
  - `{"action":"tool","tool":...,"params":{...},"rationale":...}`
  - `{"action":"finish","summary":...}`
- 输出经 `parse_decision` 校验（未知 action、空工具、params 非对象、非法 JSON 都抛 `PolicyError`）；`NativeConductor` 捕获后以 `execution_error` 停止，不执行任何半成品决策。
- 密钥只从环境/构造参数读入进程内存，不写会话、不写回执；策略不直接接触 journal/rollback/签收。
- 审批工具：模型可以“请求”调用 adopt/bundle，但网关会返回 `ApprovalRequired`，`conductor` 暂停等待评审人令牌；模型无法伪造令牌。

## 2.2 打包探针（2026-12-01）

| 探针 | 内容 | onedir | zip | 结果 |
| --- | --- | --- | --- | --- |
| `AgentDNative` | AgentD conductor（无 LangGraph） | 61.9 MB / 105 文件 | 30.6 MB | 构建/运行 OK |
| `AgentDProbe` | AgentD conductor + LangGraph 适配器 | 80.9 MB / 165 文件 | 43.9 MB | 构建/运行 OK |
| `AgentDLangGraph` | 独立构建并运行带 MemorySaver 的 StateGraph | 42.1 MB / 132 文件 | — | 冻结态运行 OK（value=2） |

结论：PyInstaller 能收集 LangGraph 的动态导入并在冻结进程运行；在 AgentD 探针上引入 LangGraph 的增量约 **+19.0 MB onedir / +13.3 MB zip**，接近但超过“≤15 MB”的建议门槛。是否默认包含需在产品完整构建上复核；在此之前保持可选 extra。

## 3. 审批令牌

- 令牌由操作者/评审人签发：`approval.issue_token(secret, scope=tool, params=params, actor="agent"|"operator")`。
- 绑定 `scope` + `params_digest` + 过期时间；使用后写 `approvals.jsonl`（一次性）。
- 编排层只透传令牌，不缓存、不落盘密钥；Native 返回 `approval_request`，LangGraph 通过 `interrupt` 暴露同一结构。
- 网关返回的是 `Envelope(ok=False, error.type="ApprovalRequired")` 而非异常；`NativeConductor` 已按该形状识别（实际集成时修复）。

## 4. 本次实现改动

- `src/score_parts/agentd/conductor.py`（新增）：Decision/Policy/Config/ApprovalRequest/ConductorResult/NativeConductor/ScriptedPolicy。
- `src/score_parts/agentd/adapters/langgraph_conductor.py`（新增）：StateGraph 实现与检查点/中断恢复。
- `src/score_parts/agentd/tools/_registry.py`：`describe(include_schema=True)` 输出工具 JSON Schema，供 policy 构造提示。
- `src/score_parts/agentd/tools/write.py`：`_source_for` 支持外部 attach 批次的 `source`（桌面批次没有会话内 `score_id`）。
- `src/score_parts/agentd/runtime/rollback.py`：写事务支持会话外文件（外部批次 manifest/report）——备份到 `backups/<token>/external/NNN/<name>`，`RestoreItem.path` 记绝对路径，`apply_undo` 已支持绝对路径恢复。
- `tests/agentd/test_conductor.py`（新增，7 测试）：native happy path、no_progress、step_limit、审批中断→令牌恢复、LangGraph happy path、LangGraph 审批中断→恢复、只读完成不写 journal。
- `pyproject.toml`：新增 `orchestrator = ["langgraph>=1.0,<2"]`（默认安装不含）。

## 5. 验证

- `tests/agentd/test_conductor.py`：7/7 OK（约 235 s）。
- agentd 全套与全仓库测试：见 `output/agentd-conductor-20261130/` 日志。
- 测试使用 `tests/agentd/helpers.py` 的 80 小节夹具；外部批次通过 `CaseStore.attach_batch` 挂载，验证桌面主流程同路径。

## 6. 限制与风险（需在发布前处理）

1. **打包**：LangGraph 带入 `langchain-core`、`langsmith`、`langgraph-checkpoint`、`httpx2`、`orjson`、`pyyaml` 等约 20 个包；探针实测冻结态可运行，增量约 +19 MB onedir / +13.3 MB zip。完整产品构建尚未重打，发布前需复核；默认 native，不装 extra 时行为不变。
2. **检查点非持久**：`MemorySaver` 不能跨进程恢复；跨进程继续需要改 `SqliteSaver` 或由 AgentD journal 重放（推荐后者）。
3. **无 LLM policy**：编排层只提供接口；真实模型 policy（工具描述→决策 JSON、失败重试、预算）尚未实现。
4. **遥测**：LangGraph/langsmith 默认不开 tracing；发布包需确认不因环境变量意外上报。
5. **重试/取消**：只按步数与无进展停止；超时/取消/预算（W5 Budget）尚未接入。
6. **回放**：`replay` 仍只覆盖读路径；写链回放需按 `mode=write_chain` 解释（W2 已有工具链比对）。
7. **旧批次**：没有 `session` 的旧批次需先 attach；外部批次撤回依赖绝对路径备份（已支持）。

## 7. 后续

- 桌面增加“Agent 运行”入口（选择 policy/预算，展示 observation 流与审批请求）。
- 接入 W5 预算与超时；`approval_request` 在桌面直接弹签批。
- 真实模型 policy：工具 schema 注入、结构化输出、失败自纠；仍以 AgentD 回执为事实源。
- 打包验证通过后，把 `orchestrator` 加入构建依赖或保持可选。
