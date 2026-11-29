# AgentD W2/W3 实现说明（离线交付内核）

W2「对话与首排」与 W3「写与审批」在 W1 契约内核上落地。本轮不含对话面板与 LLM
调度循环（见「边界」），但把 Agent 将来要调用的写工具、审批令牌、回滚与回放全部
做成离线可测、可审计的命令行能力。

## 能力清单

| 层 | 工具/命令 | 说明 |
| --- | --- | --- |
| W2 写 | `import_score` | 把总谱复制进会话 `case/sources/`，登记 sha256 与声部元数据（operator-only） |
| W2 写 | `extract_parts` | 会话内总谱 → 分谱批次（复用 `batch.run_batch`，含规则首排） |
| W2 写 | `first_layout` | 对批次中尚未尝试的声部补做规则首排 |
| W2 写 | `render_candidate` | 按显式页界调用 `layout_candidate` 生成候选，记录 `layout_candidate` |
| W2 写 | `discard_candidate` | 候选移入 manifest 的 `discarded_candidates` 存档（不静默删除 PDF） |
| W3 写 | `revert` | 按 `undo_token` 恢复备份，校验 sha256，一次性应用 |
| W3 审批 | `adopt_candidate` | 需一次性审批令牌；候选提升为交付版并写 `previous_layout` |
| W3 审批 | `bundle_delivery` | 需一次性审批令牌；`make_bundle(confirm_review=True)` 生成 `delivery.zip` |
| CLI | `agentctl` | 上述全部工具 + W1 只读工具 + `replay`/`journal`/`receipt` |

## 命令示例

```bash
PY=.build-venv/Scripts/python.exe
OUT=output/agentd-w2w3-20261130
$PY -m score_parts.agentd.cli session --session $OUT/session --case demo --create
$PY -m score_parts.agentd.cli import  --session $OUT/session --source fixture.musicxml
$PY -m score_parts.agentd.cli extract --session $OUT/session --score-id demo
$PY -m score_parts.agentd.cli render  --session $OUT/session --batch-id <batch> \
    --part P1 --page 1 --break-before 75

# 人工签批：打印一次性令牌（不是密钥）
$PY -m score_parts.agentd.cli approve-token --session $OUT/session \
    --scope adopt_candidate --params '{"batch_id":"<batch>","part":"P1"}'
$PY -m score_parts.agentd.cli adopt --session $OUT/session --batch-id <batch> \
    --part P1 --approval-token <token>
$PY -m score_parts.agentd.cli bundle --session $OUT/session --batch-id <batch> \
    --approval-token <token>

$PY -m score_parts.agentd.cli check  --session $OUT/session --batch <batch_dir> --part P1
$PY -m score_parts.agentd.cli journal --session $OUT/session --limit 20
$PY -m score_parts.agentd.cli replay  --session $OUT/session
```

写命令支持 `--actor agent|operator` 与 `--expect-state <digest>`（乐观锁；不传则不强制）。
退出码：`0` 回执 ok；`1` 回执 ok=false（含审批失败/参数错误）；`2` 会话/CLI 错误。

## 审批令牌（C3）

- 令牌格式 `v1.<base64url(payload)>.<hmac_sha256>`，载荷绑定 `actor + scope + params_digest + nonce + 签发/过期时间`。
- scope 即工具名；`params` 必须是该工具调用的完整参数，任何字段变化都会导致“改后批”拒签。
- 令牌一次有效：成功执行后 nonce 写入 `session/approvals.jsonl`；重放/复用直接拒绝。
- 默认 TTL 900 秒；`--ttl` 可调。签名密钥每次会话生成、只存在于 `session.json`（`approval_key`）。
- 失败关闭：无令牌、伪造、过期、scope/参数不符、已使用均返回 `ok=false` 回执，不产生文件改动。

## 回滚（C5）

- 每个写工具在 handler 之前登记 `modify`（已存在文件）与 `create`（新建路径）；事务把被改文件复制到
  `session/backups/<undo-token>/`，并记录原 sha256。
- 回执中返回 `undo.token`；`revert` 按记录恢复备份（逐文件校验 sha256）并删除 `@new` 路径，然后把
  记录改名为 `<token>.applied.json` —— 同一令牌不能应用两次。
- `revert` 本身也是新回执，可被审计。

## 回放语义（两种模式）

- `read_only`：W1 会话（仅只读工具）逐条重新执行，要求除 `duration_ms`/`created_at` 外逐字段一致，
  并重算所有 artifact 摘要。
- `write_chain`：W2/W3 会话含写工具时，写工具会分配随机 candidate id、覆盖共享 manifest，且后续
  读回执的输入可能已被回滚，因此不再重新执行，改为校验回执哈希链：每条 `state_before_digest`
  必须等于上一条的 `state_after_digest`，最后一条必须等于会话当前状态；只读回执仍要求状态不变。
  输出 `mode`、`write_chain`、`chain_final_digest`、`final_matches_chain`。

这一模式意味着：写会话的回放证明「每一步都发生在它声称的状态之上、顺序未被篡改」，
而不是「写操作可逐字节重现」。要逐字节重现，需固定 RNG 与时间（未列入 W2/W3）。

## 本轮验证

- 单元/集成测试：`tests/agentd` 114 tests OK（见 `agentd-tests.log`）；覆盖契约、网关、
  只读工具、写工具、审批、10 次回滚字节一致、e2e adopt→bundle→revert、CLI 往返、截断回执。
- 对抗测试：`tests/agentd/test_adversarial_w3.py` 36 条全部通过（令牌缺失/伪造/过期/
  改后批/跨会话/复用、审批绕过、状态冲突、路径穿越、未知工具、越界页界、回滚重放、
  operator-only 绕过）。
- 离线演示：`output/agentd-w2w3-20261130/run_demo.py`（80 小节 fixture）跑完
  `import → extract → render → adopt → revert → bundle → check → replay`，
  `demo.json` 记录每步退出码、stdout、manifest 摘要与回放结论。
- 完整套件：`python -m unittest discover -s tests`（见 `full-tests.log` 与 §验收结果）。

## 边界（明确未做）

- 没有对话面板与 LLM 调度循环（W2 计划中的「对话与首排」只实现了确定性工具链）；
  没有事实 lint、成本台账、预算循环。
- `import_score` 仍是 operator-only：模型不能自行决定上传哪份总谱。
- `render_candidate` 只接受显式 `page`/`break_before`，模型不能直接传 layout 字典。
- 5→4 页等“改变页数”的排版仍不在工具约束内（沿用产品既有边界）。
- write_chain 回放不重新执行写工具（见上）。
- 尚无桌面 UI 集成；本轮是命令行/内核层。

## 验收结果

> 运行 `python -m unittest discover -s tests/agentd`：114 tests OK（约 10 分钟，主要耗时在
> 真实 PDF 渲染）。
>
> 运行 `python -m unittest discover -s tests`：见 `output/agentd-w2w3-20261130/full-tests.log`。
>
> 离线演示：`replay_consistent=true`、adopt 回滚后 manifest 恢复、bundle 产物可校验。

## 证据

`output/agentd-w2w3-20261130/`：

- `run_demo.py`、`demo.json`、`logs/`（每条命令的 stdout/stderr 与退出码）
- `session/`（`session.json`、`journal.jsonl`、`receipts/`、`backups/`、`rollbacks/`、`case/`）
- `full-tests.log`、`agentd-tests.log`
- `SHA256SUMS.txt`

`output/` 已在仓库 `.gitignore` 中；证据随工作区保留、不进入 git。
