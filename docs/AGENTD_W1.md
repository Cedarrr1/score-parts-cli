# W1 交付内核（agentd）

本目录记录 W1 的实现边界、命令与验收方式。计划原文见 `docs/AGENTD_PLAN.md`。

## 目标与边界

W1 只做“离线、可回放、无模型”的内核，不接模型、不写文件、不联网：

- C1 回执 Envelope：每次工具调用生成唯一回执，含参数/结果摘要、证据、工件 sha256、前后状态摘要、耗时与序号。
- C2 状态快照：会话状态以文件摘要表示，写工具入参要求 `expected_state` 乐观锁（W1 只注册写工具壳，尚未启用）。
- C5 回滚记录：写工具必须携带回滚记录（W1 冻结结构）。
- C3 审批令牌：W1 失败关闭（一律拒绝），计划 W3 接入 HMAC 一次性令牌。
- L2 网关：工具注册、参数校验、operator/agent 权限、失败也写回执、只读工具禁止改变状态、工件返回前重新校验 sha256。
- 三个只读工具：`inspect_score`、`analyze_boundaries`、`check_layout`（均 `operator_only`，只接受本地路径）。
- `agentctl` CLI：`tools / session / inspect / boundaries / check / checkup / journal / receipt / replay`。
- 回放：按 journal 逐条重跑只读工具并逐字段比对（忽略 `duration_ms`、`created_at`），同时校验回执文件与工件 sha256。

## 使用

```bash
cd D:/乐谱/score-parts-cli
export PYTHONPATH=src
PY=.build-venv/Scripts/python.exe

# 1) 会话
$PY -m score_parts.agentd.cli session --session ./tmp/session --create

# 2) 三个只读工具
$PY -m score_parts.agentd.cli inspect   --session ./tmp/session --file <score.musicxml>
$PY -m score_parts.agentd.cli boundaries --session ./tmp/session --batch <batch> --source <score.musicxml> --part P1
$PY -m score_parts.agentd.cli check      --session ./tmp/session --batch <batch> --part P1

# 3) 完整体检（每个分谱 check_layout + 页界分析）
$PY -m score_parts.agentd.cli checkup --session ./tmp/session --batch <batch> --source <score.musicxml>

# 4) 回放与审计
$PY -m score_parts.agentd.cli journal --session ./tmp/session
$PY -m score_parts.agentd.cli receipt --session ./tmp/session --seq 1
$PY -m score_parts.agentd.cli replay  --session ./tmp/session   # 一致退出 0，不一致 1
```

安装为可执行命令后可直接用 `agentctl`（`pyproject.toml` 已注册 `agentctl = "score_parts.agentd.cli:main"`）。

## 证据与退出码

- 会话目录：`session.json`（状态摘要/序号/初始状态）、`journal.jsonl`、`receipts/<seq>-<tool>.json`、`tmp/`。
- 回执字段：`envelope_version/tool/tool_version/session_id/seq/ok/params/params_digest/result/result_digest/artifacts/evidence/warnings/error/undo/state_before_digest/state_after_digest/duration_ms/created_at`。
- `checkup` 输出含 `ok`、`parts`、`boundary_totals`；任一工具 `ok=false` 时退出 1。
- `replay` 输出 `records/matched/mismatches/artifact_failures/receipt_failures/state_unchanged/consistent`；`consistent=false` 退出 1。
- 参数/契约/会话错误退出 2，并打印具体原因。

## 测试

```bash
PYTHONPATH=src .build-venv/Scripts/python.exe -m unittest discover -s tests/agentd -v
```

覆盖：契约（C1/C2/C5/C3）、网关失败关闭、参数校验、只读不改状态、工件 sha 漂移、证据非空、回执/journal、篡改检测、回放一致、CLI 端到端、离线 checkup。

## 验收结果（2026-11-30）

- 单测：`python -m unittest discover -s tests/agentd` → 55 tests OK；
  完整套件 `python -m unittest discover -s tests` → 199 tests OK。
- 离线完整体检（Grosse Fuge Op.133，4 声部批次）：`checkup ok=true`，9 条工具回执；
  页数 12/12/11/11；页界 `verified=12, none=30, unknown=0`；工具耗时合计约 172.8 s。
- 回放：同一会话 10 条回执 `matched=10, consistent=true, state_unchanged=true`，
  0 mismatch / 0 artifact failure / 0 receipt failure。
- 证据目录：`output/agentd-w1-20261130/`（checkup.json、replay.json、session-gf/、full-tests 日志、README）。

## 限制（W1 显式不做）

- 不启写工具（`import_score/extract_parts/first_layout/render_candidate/discard_candidate/revert` 只有壳，调用返回“尚未启用”）。
- 不接模型、不联网；`analyze_boundaries` 在缺少 `layout_metrics` 时用本地 Verovio 重渲染校验，可能较慢。
- 回执里的 `evidence` 是证据对象（来源/定位/结论/摘要），不是原始大文件；原始工件按 sha256 引用磁盘文件。
- 回放依赖源谱、批次与工作区路径仍然存在；跨机回放需同步这些输入。
