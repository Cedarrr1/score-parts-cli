# Agent 系统框架决策备忘（2026-11-30）

> 范围：是否在现有 AgentD 内核之上引入成熟 agentic 框架；以及未来 4 周的计划。
> 结论先说：**不替换内核，先做“编排层适配 + 限时评估”**；多 agent 框架（AutoGen/CrewAI）不进入候选；只有在评估门槛全部通过后才允许框架接管 L3 调度，文件系统/回执/审批/回滚仍是唯一事实源。

## 1. 现状与约束

- 自有内核已落地：21 个 Python 文件、约 5.1k 行、18 个工具、136 个 agentd 测试；契约（Envelope/StateSnapshot/ApprovalToken/Evidence/UndoRef）、会话 journal、replay、预算、审批令牌、回滚、桌面主流程桥接（`e33fe38`）。
- 产品约束：Windows 便携包（PyInstaller）、离线可用、无网络也能完成规则路径；模型只是可选决策点。
- 审计约束：文件系统是唯一事实源；写操作必须可回滚；采用/打包必须人签；所有结论必须能对应回执与哈希。
- 已验证结论：版面收益来自规则，Agent 的增量在“需求翻译、状态推进、证据整理、交付核对、失败恢复”，不在生成更聪明的版面。
- 这些约束决定：**框架只能做 L3 调度，不能拥有状态、不能绕过审批、不能引入不可离线的运行时依赖。**

## 2. 框架能解决什么、不能解决什么

| 需求 | 成熟框架的贡献 | 我们的内核是否已覆盖 |
| --- | --- | --- |
| 多步工具调用循环 | 有（graph / agent loop） | 部分：工具与回执有，循环未做 |
| 中断/人审（interrupt） | LangGraph/Pydantic AI 有 | 审批令牌有，但“暂停-恢复”未做 |
| 持久化检查点 | 有（checkpointer） | 有 journal/replay，且是审计事实源 |
| 可观测/追踪 | 有（tracing） | 有 receipt/journal；缺 span 视图 |
| 评测/回归 | 部分（Pydantic Evals 等） | 自建 benchmark/黄金会话更贴合 |
| 回滚/补偿 | 基本没有 | 已有事务+undo |
| 离线/审计级回放 | 多数不保证 | 已有逐字节 replay |
| 供应链/打包 | 多数引入 10–50+ 依赖 | 当前仅 5 个运行依赖 |

**结论：框架主要补“循环 + 中断 + 可观测”，不补审计/回滚；重叠部分反而可能产生第二套状态。**

## 3. 候选与评分

权重（合计 100）：回放/审计 25、审批/回滚集成 15、离线确定性 15、打包与供应链 10、模型无关 10、测试/可观测 10、维护成本 10、生态成熟 5。评分 1–5，加权后满分 5。

| 方案 | 回放 | 审批/回滚 | 离线 | 打包 | 模型无关 | 测试/观测 | 维护 | 生态 | 加权 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 自研 Conductor（在 AgentD 上扩展） | 5 | 5 | 5 | 5 | 5 | 4 | 4 | 2 | **4.55** |
| Pydantic AI | 3 | 3 | 4 | 4 | 5 | 4 | 4 | 3 | 3.45 |
| LangGraph | 3 | 4 | 4 | 3 | 4 | 4 | 3 | 5 | 3.55 |
| OpenAI Agents SDK | 2 | 3 | 3 | 4 | 3 | 3 | 3 | 4 | 2.90 |
| Semantic Kernel | 3 | 3 | 4 | 3 | 3 | 3 | 3 | 3 | 3.05 |
| AutoGen / AG2 | 2 | 2 | 3 | 3 | 3 | 2 | 2 | 3 | 2.35 |
| CrewAI | 1 | 2 | 3 | 3 | 3 | 2 | 2 | 3 | 2.05 |
| Temporal / DBOS（耐用执行） | 4 | 3 | 4 | 2 | n/a | 4 | 3 | 4 | 2.95 |

判断：
- **自研仍是最匹配**：审计、离线、打包、审批回滚四项直接满分；缺口是循环、中断、可观测，工作量约 2–3 周。
- **LangGraph** 是唯一值得认真评估的编排框架：graph 状态机 + interrupt + checkpointer 与“人在环”契合；风险是第二套持久化状态、依赖与版本节奏。
- **Pydantic AI** 类型与结构化输出最好，但持久化/中断较弱；若未来强化“任务书结构化 + 多模型”，它是最佳“模型抽象层”候选。
- **多 agent（AutoGen/CrewAI）不选**：当前是单操作者、单流程、强审计场景，多 agent 只增加不可回放性与成本。
- **Temporal/DBOS** 只在“需要跨机器/长时任务的耐用执行”时才考虑；当前桌面本地进程 + journal 已够。

另有一条**低成本中间路线**（推荐并行采纳）：
- 采用**标准协议/约定**而不引入运行时：MCP 的工具描述/JSON Schema 形式、OpenTelemetry GenAI 语义约定（用于 span 命名与成本属性）、OpenAI 兼容 tool-calling 消息格式。
- 这样未来接外部 agent 或换模型时不用重写契约。

## 4. 推荐方案

**A. 保持 AgentD 为事实源，编排层做“可替换适配器”。**

```
L4 桌面（已有 UI + 签收）
L3 Conductor（可替换：native | langgraph | pydantic-ai 适配器）
L2 AgentD Gateway（注册表/校验/审批/回执/journal/replay）
L1 18 个领域工具
L0 确定性内核
```

规则：
1. Conductor 只拿句柄与工具 schema，不碰路径；每步必须落 AgentD 回执。
2. 框架的 checkpointer 不得作为生产事实源；恢复以 journal 为准（框架状态可作为缓存，丢失可重放）。
3. 人审中断统一映射为 ApprovalToken/Interrupt 事件，桌面只认一种协议。
4. 所有框架依赖必须离线可打包、可被 PyInstaller 收集、可关闭网络遥测。
5. 默认 `native`；框架适配器用 feature flag（如 `SCORE_PARTS_ORCHESTRATOR`），回退一键切回。

**B. 先做 5 天 spike，再决定是否引入 LangGraph 或 Pydantic AI。**

## 5. 计划（4 周）

### P0（第 1 周）：Conductor v0（不引入框架）
- 定义 `Plan / Step / Observation / StopReason / Interrupt` 五个结构（JSON 可序列化、带 digest）。
- 单循环：每步一次模型调用 → 工具调用 → 回执落 journal；上限 12 步、连续 2 步无进展即停、预算耗尽即停。
- 事实 lint v1：结论必须引用回执/证据，否则降级“未核实”。
- 确定性假模型（scripted model）测试：10 个用例，离线、可回放。
- 产出：`docs/AGENTD_CONDUCTOR.md` + `tests/agentd/test_conductor.py`。

### P1（第 2–3 周）：框架评估 spike（限时 2×3 天）
同一场景实现两遍：分析 → 试排 → 验版 → 请求采用（中断）→ 恢复 → 打包前检查。
- 候选 1：LangGraph（graph + interrupt + checkpointer）
- 候选 2：Pydantic AI（typed deps + tools；持久化用我们的 journal）
度量：代码行数、新增依赖数与安装体积、PyInstaller 构建结果、进程被强杀后恢复、回放一致性、离线测试通过率、模型切换工作量、审批/回滚接入难度、许可证。
- 通过门槛（全部满足才引入）：回放逐字节一致；离线测试 100% 通过；打包体积增加 ≤ 15 MB 且构建成功；无强制网络/遥测；审批与撤回无第二套语义；代码净减少或新增 ≤ 600 行。

### P2（第 3–4 周）：决策与集成（或放弃）
- 通过：在 `ConductorAdapter` 后接入，默认仍 native，feature flag 灰度；journal 权威。
- 未通过：保留自研循环，记录评估报告作为决策证据。
- 产出：`docs/AGENTD_FRAMEWORK_EVAL.md`（含数字与结论）。

### P3（第 5 周起，按需）
- 黄金会话集 ≥ 12、模型切换门禁、成本台账（token/耗时/价格快照）。
- 可选：MCP server 暴露 18 工具给外部 agent（仍经 AgentD 网关与审批）。
- 可选：OpenTelemetry span（本地 JSON exporter，不默认联网）。

## 6. 明确不做

- 不引入 LangChain Chains/LangGraph 作为状态与业务事实源；
- 不使用 AutoGen/CrewAI 的多 agent 协商作为主流程；
- 不在生产默认开启云 tracing（OpenAI/Anthropic 平台侧 trace）；
- 不为“框架化”重写 18 个工具与契约；
- 不允许框架绕过 ApprovalToken 或 journal。

## 7. 风险与缓解

| 风险 | 缓解 |
| --- | --- |
| 框架 checkpointer 与 journal 双写不一致 | 框架状态视为缓存；恢复只读 journal；回放测试覆盖强杀 |
| 依赖膨胀影响 Windows 打包 | spike 阶段即以 PyInstaller 构建为门槛；必要时 vendor 精简 |
| 版本升级破坏契约 | Conductor 接口锁定；框架适配器隔离在 `agentd/adapters/` |
| 遥测/联网默认开启 | 显式关闭并加离线测试；启动即断网跑一轮 |
| 双实现长期并存 | P2 后二选一，未选中的适配器删除或冻结 |

## 8. 需要你拍板的三件事

1. 是否批准 P0（1 周 Conductor v0，不引入框架）？
2. spike 候选是否就取 **LangGraph + Pydantic AI** 两家？
3. 引入门槛是否采用第 5 节的五条硬指标（尤其“打包体积 ≤15 MB、回放逐字节一致”）？

> 建议：P0 立即启动；P1 在 P0 完成后用 5 个工作日完成；P2 只做一次决策，不做长期并行。
