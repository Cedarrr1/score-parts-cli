# 回执架构 · 乐谱交付 Agent 系统设计与落地计划

> 一页交互版见 `index.html`。本文是同一份设计的可复制文字版，供评审、归档与排期使用。
> 版本 v1.0 · 2026-11-29 · 内部设计提案
> 依据：`output/layout-agent-acceptance/`、`CONCLUSIONS-20261129.md`、`PRODUCT_PROGRESS_AND_ROADMAP.md`、`docs/AGENTIC.md`

---

## 0. 一句话

**别把它做得更聪明，把它做得更可交付。** 把 Agent 从"生成候选的模型"改成"在确定性规则内核之上、受契约约束的调度器"：它只做工具选择、参数翻译、状态推进、解释与交付核对，不碰排版计算、不碰任意路径、不绕审批。

## 1. 诊断：验收已经给出答案

| 证据 | 数字 | 对架构的含义 |
|---|---|---|
| 同工具对照（规则 vs Agent 同一分页工具） | 4 组中 3 组逐字节相同 | 版面收益来自规则；Agent 没有"做出规则做不出的版面"的证据 |
| 单轮耗时 | 26.7–41.3 s（3 次模型调用）vs 规则 7–33 s | 慢 2–5 倍且依赖在线；模型只该出现在决策点 |
| 13 页真实首检 | 7 条 AI 提示，0 条被证实 | "AI 看页面图"不能作为交付结论，只能做辅助信号 |
| 共同休止数据 | 160 份 MusicXML 仅 8 个可用候选 | 证据不足时系统必须敢说"核实不到"，而不是猜 |
| Grosse Fuge 首导 | 0/4 声部可自动交付；试排后 P1/P4 采用 | 真实价值是"人定目标 + Agent 试排 + 谱务审阅" |
| run3 交付标签 | 原版 19 页写成 17 页 | 没有记录与断言，"最后一公里"会以最便宜的方式出错 |

结论：布局与分页继续归规则；**Agent 的战场在"规则之间"——需求翻译、状态推进、证据整理、交付核对、失败恢复。**

## 2. 四条铁律

1. **文件系统是唯一事实源。** 对话只是指令；每轮从 `case.json` / `session.json` / manifest 重建状态，不靠聊天记忆。
2. **没有回执，就等于没发生。** 所有工具统一 envelope：`ok / params_digest / artifacts+sha256 / state_before→state_after / warnings / evidence / undo / duration`。
3. **没有回滚，就不许写。** 写工具必须自带 `.bak` 与 `undo_token`；采用与打包永远需要人签发的 approval token。
4. **没有出处，就不许说。** 任务书字段只能来自工具回执或用户原话；说"可交付"必须附产物哈希与检查清单，否则降级为"未核实"。

## 3. 五层架构

```
L4  EXPERIENCE   试验台 Assay / 驾驶舱 Cockpit / 会话入口 + 审批卡 + 命令面板（人在这里签字）
L3  ORCHESTRATION  调度器 Conductor：规划 / 工具调用 / 预算 / 中断恢复 / 解释（模型只在这一层）
L2  CAPABILITY     网关 Gateway：注册表 · 路由 · 校验 · 幂等 · 审批令牌 · 回执 · 审计
L1  DOMAIN         15 个领域工具：只读 / 写 / 审批三种而已（业务语义全在这里）
L0  KERNEL         确定性内核：首导 / 分页 / 休止 / 渲染 / 校验 / 调查 / manifest（不许 import UI）
```

**依赖方向**：只允许上层调下层；内核不 import 任何 Agent 代码；UI 不写业务规则；调度器不直接碰路径，只能拿句柄 ID。

**一次"再排一版"的完整路径**：`analyze → render_candidate → verify_output → diff_candidates`（全部只读）→ 向人展示 → `adopt`（人签）→ `bundle`（人签）→ `audit_delivery`。第 3 步产物哈希不一致就中断并 `revert`，这正是"回放"能证明的事。

## 4. 五份契约

| ID | 契约 | 解决什么 | 当前病 |
|---|---|---|---|
| C1 | 回执 Envelope | 参数、产物、哈希、耗时、证据、undo | 现在结果只在日志里；失败路径不写 session |
| C2 | 状态快照 | 乐观锁 `expected_state` + `state_digest` | 状态漂移、并发写、断点后重复采用 |
| C3 | 审批令牌 | HMAC over `actor + scope + params_digest + nonce`，一次性 | 聊天里回"确认"无法防过期、防改后批 |
| C4 | 证据对象 | `{source, locator, claim, digest}`，无出处的事实不许说 | 7 条提示 0 条证实 |
| C5 | 回滚记录 | `.bak + sha256 + undo_token`，写工具强制；回滚本身记一条 | 改坏只能手工恢复 |

**落地顺序**：C1 → C2 → C5 → C4 → C3。理由：先让"发生了什么"可重放（M01/M02）；再让"改坏了"可恢复（M03）；证据与审批放在 W3 之后（M04/M09）。C3 最后，因为它依赖前四者的 ID 体系。

## 5. 十五个工具（另有三项退役）

| # | 工具 | 类 | 关键输入 | 关键输出 / 不变量 |
|---|---|---|---|---|
| 1 | `inspect_score` | R | file | 曲目/声部/小节/页数；**不渲染** |
| 2 | `verify_output` | R | output_id | 结构、页数、几何、PDF 可打开；独立于渲染器 |
| 3 | `check_layout` | R | output_id | 过密、碰撞、谱表高度；`notice` 级不下结论 |
| 4 | `analyze_boundaries` | R | part_id | 页界候选、`rest_seconds`、`confidence`、`source` |
| 5 | `investigate` | R | issue_id | 页码、小节、相邻页图、证据链 |
| 6 | `diff_candidates` | R | a, b | 页级差异 + 指标差异（ε 口径） |
| 7 | `audit_delivery` | R | bundle_id | manifest / SHA256SUMS / reviewed 三态一致 |
| 8 | `import_score` | W | path | 规范化副本 + case_id；只读源文件 |
| 9 | `extract_parts` | W | case_id | 分谱集合 + 引用关系；失败可回滚 |
| 10 | `first_layout` | W | case_id, opts | layout 产物 + 门槛结果；页数/谱表不变 |
| 11 | `render_candidate` | W | params | 候选 PDF + 参数回执；**不采用** |
| 12 | `discard_candidate` | W | candidate_id | 不可变归档，不静默删除 |
| 13 | `revert` | W | undo_token | 字节一致恢复；写工具标配 |
| 14 | `adopt_candidate` | A | candidate_id, token | 提升为交付版；需 C3 令牌 |
| 15 | `bundle_delivery` | A | set, token | 交付包 + manifest；需 C3 令牌 |

已退役：`patch_layout`（后门，无回执）、`set_approval`（聊天即审批）、"AI 单页视觉检查作为主路径"（0/7 证实）。

## 6. 八周落地

| 波次 | 时间 | 主题 | 交付 | 出口门禁 |
|---|---|---|---|---|
| W1 | 第 1–2 周 | 契约与骨架 | 工具外壳、registry、权限分级、回执 schema；3 个只读工具（inspect / analyze_boundaries / check_layout）；`agentctl` CLI 与 replay 读路径；20 条契约测试进 CI | 同一只读会话回放 10/10 一致；断网无模型完成一次完整体检 |
| W2 | 第 3–4 周 | 对话与首排 | import_score / first_layout / render_candidate 接入；桌面对话面板；每轮状态重建 + 预算 + 无进展即停；事实 lint v1；成本台账 | 真实总谱上传→首导→体检→带引用报告；参数零绝对路径；预算耗尽可停 |
| W3 | 第 5–6 周 | 写与审批 | 审批令牌与审批卡、过期拒签；adopt / discard / revert；三态标签；乐观锁与单写者；回执浏览 | 30 个对抗用例全过；10 次回滚字节一致；界面零误标（M03/M09） |
| W4 | 第 7–8 周 | 交付与调查 | investigate 进工具面；diff_candidates 逐页对照；bundle_delivery + audit_delivery + SHA256SUMS；盲评协议与采用率 | Grosse Fuge 双声部端到端跑通；独立脚本校验 bundle；一次真实排练交付入账 |
| W5 | 第 9 周起 | 度量与放宽 | 黄金会话集 ≥12；模型切换门禁；休止标注 30 段；5→4 页 feature flag；月报 | 换模型先出 diff 报告；5→4 页隔离验收；rest_seconds null 率可解释 |

**关键路径**：W1 契约 → W2 对话 · 首排 → W3 审批 · 回滚 → W4 交付。W5 不在关键路径上，可以推迟，但回执与状态不能。

**只给两周怎么办**：冻结 C1/C2/C5，包 3 个只读工具，打通"导入 → 首导 → 体检 → 回放"。判断标准：拔掉网线，重放今天的一轮，得到逐字节相同的结果。

**团队 2 人**：A = 内核 + 工具 + 测试；B = 网关 + runtime + CLI + 桌面接入。评审角色独立于实现（谱务或制作负责人）。

## 7. 十二项验收（能变红的数字）

| ID | 指标 | 目标 | 当前 |
|---|---|---|---|
| M01 | 会话回放一致率 | 100% | 未建 |
| M02 | 未审批写操作 | 0 | 未测 |
| M03 | 回滚字节一致 | 10/10 | 手工兜底 |
| M04 | 无出处事实 | 0 | 7 条 0 证实 |
| M05 | 规则/Agent 结果等价 | ≥3/4 | 3/4 |
| M06 | 盲审可交付率 | 基线 +10pt | 2/3 |
| M07 | 单轮时延 P50 | ≤45 s | 26.7–41.3 s |
| M08 | 休止边界通过 | 2/2 | 0/2 |
| M09 | 交付标签准确 | 100% | 曾 19→17 |
| M10 | 真排练交付 | ≥1/月 | 1 次 |
| M11 | 单次交付成本 | 有账 | 未计 |
| M12 | 工具越权路径 | 0 | 未测 |

## 8. 反目标

- `_render` 要求页数与谱表高度不变 → **本轮不承诺 5→4 页**，单独立项、单独验收。
- 不做多 Agent 编排、不做向量记忆：状态分散会让回放先失效。
- 不让模型直出排版参数、不碰路径：只经工具与门槛。
- 不做云端协作与自研 OMR；OMR 只作为未来上游。
- 不把时长门槛（如 0.8 s vs 2 s）交给模型"理解"；口径必须写进参数并由回执复述。

## 9. 目录落点

```
agentd/
├─ contracts/   envelope.py · receipt.py · state.py · approval.py
├─ tools/       _registry.py · read.py · write.py · approve.py
├─ runtime/     loop.py · journal.py · replay.py · budget.py
└─ cli.py       agentctl tools | replay | run

tests/
├─ contract/    回执、状态、回滚的第一批测试
├─ replay/      fixture 会话与产物哈希
└─ adversarial/ 过期审批、重复采用、改后批
```

## 10. 需要拍板的三件事

1. **审批人是谁**——谱务本人，还是制作负责人？决定令牌签发者与责任边界。
2. **交付封存是否双人确认**——单人快、双人稳；决定 W3 审批卡设计。
3. **单次交付成本上限**——token 与人工分钟怎么记账；没有上限，"便宜"只是感觉。

> 架构不是把模型放进去，而是把不确定性关起来。
