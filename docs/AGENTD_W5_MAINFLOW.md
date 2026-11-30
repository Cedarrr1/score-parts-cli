# AgentD 主流程正式启用（W5 前置）

日期：2026-11-30。用户决定：**桌面主流程切换到 agentd，同时保留现有操作页面；用户本人作为评审人签收。**

## 1. 主流程

```
添加总谱 / 拖入 → 生成并检查分谱（agentd import_score + extract_batch）
→ 审阅结果 → 采用候选（agentd render_layout_candidate + adopt_candidate，一次性审批令牌）
→ 评审签收（agentd record_signoff，评审人姓名与意见）
→ 人工审阅后打包交付（agentd bundle_delivery，要求签收）
→ 撤回（agentd revert，采用撤销 + 候选撤销，一次点击恢复原版）
```

桌面上仍是原来的窗口、结果列表、PDF 预览、检查按钮和研究对话框；区别是上述**状态变更**全部经过 agentd 网关，产生审批令牌、回执、回滚记录与签收文件。

## 2. 代码改动

| 文件 | 改动 |
| --- | --- |
| `src/score_parts/desktop.py` | “生成并检查分谱”改走 `AgentdGenerateWorker`（agentd import/extract）；打开批次自动建桥接会话；比较版式改走 agentd 整声部候选；撤回改走 agentd revert；新增“评审签收（人工确认）”按钮；打包前要求评审签收并显示签收人、签收时间 |
| `src/score_parts/agentd/bridge.py` | 新增 `AgentdBridge`：批次/输出目录会话、生成、整声部候选、采用、撤回链、签收、打包、源谱解析 |
| `src/score_parts/agentd/tools/write.py` | 新增 `extract_batch`（用户选定输出根目录的外部批次）与 `render_layout_candidate`（整声部重排候选） |
| `src/score_parts/agentd/tools/approve.py` | 新增 `record_signoff`；`bundle_delivery` 增加 `require_signoff` 并校验清单/PDF 摘要 |
| `src/score_parts/agentd/runtime/workspace.py` | `attach_batch` 支持外部批次并可重复登记；`create_parts(..., output_root=)` |
| `src/score_parts/agentd/runtime/rollback.py` | 回滚记录支持会话外路径（外部批次目录的创建/删除） |
| `tests/agentd/test_bridge.py` | 6 个桥接测试：挂接、生成、采用+撤回字节恢复、重启后撤回、签收门禁、签收后清单/PDF 变更拒绝 |

## 3. 签收语义

- 签收文件：`<批次>/signoff.json`，字段：format、reviewer、decision=`approved`、note、decided_at、manifest_sha256、parts[{file, sha256, pages}]、session_id。
- 签收绑定**当时的 manifest 与全部交付 PDF 摘要**；打包时重新核对，任一变化即拒绝：“签收后批次清单已变化/交付 PDF 已变化，请评审人重新签收”。
- 打包后 manifest 变为 `reviewed=true`，如需修改再交付必须重新签收。
- 桌面默认评审人从 QSettings `reviewer` 读取，首次为空时提示输入；签收为 operator-only 工具，不由 agent 自动调用。

## 4. 撤回语义

- 每次“整声部候选 → 采用”在会话内记 undo token 栈（`undo-index.json`，回执为准）。
- 桌面“撤回选中声部的重排”一次点击依次撤销采用与候选渲染：manifest 字节恢复到试排前，候选 PDF 目录被删除，`previous_layout`/`layout_candidate` 均清空。
- 桥接重启后仍可撤回（索引丢失时回退扫描 journal 回执）。

## 5. 测试与验证

- `tests/agentd/test_bridge.py`：6 tests OK（59.323 s）。
- `tests/agentd` 全套：136 tests OK（1160.395 s）。
- 全仓库：280 tests OK（1079.102 s）。
- 离屏冒烟：`MainWindow` + `AgentdBridge.for_batch(真实 Grosse Fuge 批次)` 可重载 4 声部、签收按钮可点。
- 离线真实批次演示（不联网、不调模型）：见 `output/agentd-mainflow-20261130/demo.json`。

## 6. 限制与后续

- “检查此页/调查此疑点/标记已处理”仍走原有 investigation 直写（下一阶段接入 agentd investigate/resolve）。
- 研究用“布局 Agent 两轮试排”对话框保留为非主流程入口，未接入 agentd（文档标注 Research）。
- 生成时每个总谱先复制进会话再导出到用户输出目录；大体积总谱有额外磁盘开销。
- 旧批次（没有 agentd 会话）打开后会自动补建会话；撤回时若没有 agentd 写入记录，回退旧 `previous_layout` 逻辑。
