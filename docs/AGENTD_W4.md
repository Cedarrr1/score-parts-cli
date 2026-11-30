# Agentd W4：交付与调查（2026-11-30）

W4 把 agentd 从“能写/能审批”推进到“能验版、能对照、能审计交付、能调查疑点”，并接到桌面。
四条工具全部只读、operator-only、带回执；不联网、不调用模型。

## 1. 新增工具（工具总数 15）

| 工具 | 关键参数 | 作用 |
| --- | --- | --- |
| `verify_output` | `batch_id`, `part` | 独立校验 PDF：页数、每页尺寸、PDF 头、逐页空白、manifest 页数/纸张/预期小节；输出 `issues` 与 `staff_mm` |
| `diff_candidates` | `batch_id`, `part`, `a`, `b` | 对比初版/当前/候选/已弃候选：PDF 摘要、页数、逐页墨量、layout 字段、staff/fill/finding 差异；判定 `identical/within_epsilon/differs` |
| `audit_delivery` | `batch_id`, `part?`, `bundle?` | 审计交付 ZIP：完整性、manifest reviewed、包内 PDF 与磁盘一致、PDF 头、report.html、可选 `SHA256SUMS.txt` 校验 |
| `investigate` | `batch_id`, `part`, `finding_index`, `page?`, `source?` | 对一条疑点跑本地调查器（Verovio 重放+像素比对），产出 `report.json/final.png/proof.png/render.svg` 与相邻页截图；源谱优先显式路径，其次导入记录 |

共同语义：`batch_id` 或 `batch` 二选一；`part` 支持 P1/声部名/文件名；只读工具不得改变会话状态；输出 `result` 带摘要、`evidence` 带来源，`artifacts` 记 sha。

## 2. 桌面入口

`desktop.py` 新增按钮 **AgentD 交付助手（验版/对照/审计/调查）**：要求已打开批次并选中声部，打开 `AgentdDialog`——会话目录默认 `batch_dir.parent/agentd-session-<batch>`，可新建/选择/打开会话；四个按钮 + 疑点下拉；状态与只读输出面板；调查会弹源谱选择框。UI 冒烟测试在 `tests/agentd/test_ui_w4.py`（offscreen）。

## 3. CLI

```bash
python -m score_parts.agentd.cli verify --session S --batch B --part P1
python -m score_parts.agentd.cli diff --session S --batch B --part P1 --a initial --b current
python -m score_parts.agentd.cli audit --session S --batch B --part P1
python -m score_parts.agentd.cli investigate --session S --batch B --part P1 --finding-index 0 --source 总谱.musicxml
```

退出码 0/1/2 与 W1 一致；每次调用写回执到 journal。

## 4. 测试与证据（离线）

- `tests/agentd/test_audit_tools.py`：11 tests（verify 正常/页数不符/未知声部，diff 正常/未知 ref，audit 正常/reviewed=false/无 bundle，investigate 正常/越界/未知声部）。
- `tests/agentd/test_ui_w4.py`：5 tests（CLI verify/diff/audit/investigate + offscreen 对话框）。
- agentd 全量：130 tests；全仓库：274 tests OK（1445.2 s），见证据目录 `all-tests.log`。
- 真实批次 W4 演示：使用 Grosse Fuge Op.133（4 声部、742 小节）走
  `import_score → extract_parts → render_candidate(P1,P2) → adopt×2 → bundle → verify×2 → diff×2 → audit → investigate → replay`，
  记录在 `output/agentd-w4-20261130/`（`demo.json`、session 回执、日志、SHA256SUMS）。演示完全离线，不调用模型、不上传页面。

## 5. 边界与限制

- 桌面入口仅提供四个只读动作；不含对话、预算循环、LLM 调度（W5）。
- `verify_output` 的“空白页”判定基于墨量阈值，不判断音乐内容；`audit_delivery` 对包内没有 `SHA256SUMS.txt` 的旧包给 warning 而非失败。
- 调查器仍输出“待谱务判断/无法唯一对应源小节”等保守结论；W4 不改变调查算法。
- 5 页压 4 页不在本工具能力内（`render_candidate` 要求页数不变）。
- 真实排练交付入账、盲评协议与采用率属于 W4 的“人”侧流程，需真实谱务参与；本轮只完成机器侧证据。

## 6. 与 W4 计划门禁的对照

| 门禁 | 状态 |
| --- | --- |
| Grosse Fuge 双声部端到端（verify/diff/audit/investigate） | 离线演示覆盖（见 demo.json） |
| 独立脚本校验 bundle（不信任 manifest 自述） | `audit_delivery` 用 zipfile+pypdfium2 重算 |
| 一次真实排练交付入账 | 待真实谱务/排练；本轮用 Grosse Fuge 人工确认包做离线审计 |
| 盲评协议与采用率 | 未做，需独立评审 |
