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

1. **打包**：LangGraph 带入 `langchain-core`、`langsmith`、`langgraph-checkpoint`、`httpx2`、`orjson`、`pyyaml` 等约 20 个包；PyInstaller 内存包未重建，隐藏导入/体积（预计 +15–30 MB）未验证。默认 native，不装 extra 时行为不变。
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
