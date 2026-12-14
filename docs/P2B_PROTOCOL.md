# P2b：困难布局与独立对照协议

2026-11-24。目标是让任务能够检验动态决策，而不是继续在短谱提取的 100% 基线上增加运行次数。

## 新数据与难度证据

`benchmarks/p2-hard-v2` 使用八部未进入 P2-v1 的 CC0 OpenScore 作品，每声部前 128 小节，四个作品族开发、四个测试。24 个执行任务、64 个路由任务。

每个作品/选定声部完成九组 scale×margin 的穷举渲染，共 72 份真实候选。`calibration/*.json` 固定 XML/PDF 哈希、独立源内容比较和 pypdf 页数读数，以及产品几何检查结果。`tools/audit_p2b_calibration.py` 已再次读取全部实际产物、重新运行硬检查，72/72 通过。穷举是离线标签构建，不占模型运行预算，也不向模型暴露。

执行集包含：

- 从 70/18 布局达到有见证的页数目标；
- 从 60/12 过度压缩布局恢复稀疏末页；
- 比所有九组可用布局最少页数再少一页的目标，标注为当前参数政策内不可满足。

按初始证据进一步标为 already_satisfied、page_reduction、geometric_recovery、bounded_infeasible。开发集数量依次为 2/3/3/4，测试集为 2/2/4/4。所有校准样例保留，没有因模型或基线成绩排除作品。过度压缩案例是在观察离线网格后、任何模型/控制器运行前增加的构建因素，已记录于 protocol.json，不声称完全未看标签的抽样。

边界处可能有未闭合连线/延长线，属于片段截断；不是完整演出版。独立见证核验内容、身份和页数；稀疏末页等标签仍共享产品几何检查器，尚无独立专业标注。

## 两项独立改动

路由仅比较同一 D2 描述在 legacy 与 scope 上下文下的行为。scope 明确支持的工具能力和不支持的请求，纯不支持应返回空集合，混合请求只选择可执行阶段；没有新增工具或技能正文。路由包含已存在分谱/新提取、保留移调属性/解释并改写音高、几何页面/音乐性翻页、支持与不支持混合阶段的近似词对照。开发和测试措辞分开，意图类别仍相关。每个 split 有八份独特提示文本，按四个作品族/候选排列重复为 32 个名义案例；这些重复不构成 32 个独立路由意图。路由配对分析以独特提示和四组 contrast 为单位，不按作品族虚增独立样本数。

重复加载独立比较 strict 与 idempotent 策略。后者只允许每份 skill/reference 一次“已加载”确认，不重新注入正文；第三次或后续重复停止。确认仍消耗一次模型返回/控制轮数和累计 token，预算检查先于确认执行。默认策略仍为 strict。

## 实验臂与预算

五个执行臂：workflow、rules、agent-none、agent-progressive、agent-progressive-ack。最后两个只差重复加载策略。模型、D2 描述、技能正文、工具、初始布局和预算一致：12 次领域工具、3 次修改、16,000 累计输入输出 tokens、21 控制轮。

DeepSeek 模型配置固定在数据 protocol.json；执行器在预检及每次创建适配器时匹配配置。Python、Verovio、pypdf、pypdfium2、reportlab、svglib 和 OpenAI SDK 版本进入运行时冻结。配置或依赖漂移须注册新实验。

按顺序进行：开发离线基线与路由对照 → 固定运行策略 → 测试路由对照 → 五臂困难执行。没有依据测试结果改描述、技能或恢复次数。

```powershell
score-parts-bench validate --dataset benchmarks/p2-hard-v2
score-parts-bench execute --dataset benchmarks/p2-hard-v2 --output output/p2b/offline-development --split development --arms workflow rules --repeats 1
score-parts-bench routing --dataset benchmarks/p2-hard-v2 --output output/p2b/routing-development-legacy --split development --descriptions D2 --libraries three --routing-policy legacy --repeats 1
score-parts-bench routing --dataset benchmarks/p2-hard-v2 --output output/p2b/routing-development-scope --split development --descriptions D2 --libraries three --routing-policy scope --repeats 1
# 分别替换 legacy/scope 的输出目录和 routing-policy；测试路由各 32×3=96 次请求
score-parts-bench routing --dataset benchmarks/p2-hard-v2 --output output/p2b/routing-evaluation-scope --split evaluation --descriptions D2 --libraries three --routing-policy scope --repeats 3
# 测试执行 12×5×3=180 次运行；先验证小样本入口与预算再运行
score-parts-bench execute --dataset benchmarks/p2-hard-v2 --output output/p2b/execution-evaluation --split evaluation --arms workflow rules agent-none agent-progressive agent-progressive-ack --description D2 --repeats 3
```

## 验收与统计

交付和升级都重新读取实际 XML、声部元数据、指纹和 PDF 页数，不接受仅凭回执 hard_pass 或 finding 文本的成功。不可满足任务还要求完整九状态证据均超过目标；预算中止或执行错误不得算模型主动正确升级。

分别报告各难度的 pass@1、pass^3、预算中止、与网格最少页数之差；作品族聚类配对增益/回退。路由分纯不支持、混合请求及对照组报告 exact、误选和漏选，不能用召回率掩盖过度加载。仅四个测试作品族，区间仍为探索性。

模型凭据只在临时进程环境；原始用量保留，费用若使用固定费率则明确为估算。API 错误和预算停止保留，不直接重跑失败。

## 保留旧实验

P2-v1 数据与原始 receipts 未改写，冻结哈希仍为 f022cc8d4dbd05b11f0631bd124232343d56ced167eb41d5b8ddbbbd4ea03ea6。改动前源码已归档到 `docs/baselines/p2-v1-runtime.zip`，旁边 JSON 记录归档哈希。

```powershell
score-parts-bench validate --dataset benchmarks/p2-real-v1 --data-only
```

此命令只审计历史数据，不允许用新 runtime 冒充旧实验。重跑旧分析应在新临时目录解开归档并以其作为 PYTHONPATH，保持记录的依赖版本；不能改写旧 freeze.json 使其“适配”当前源码。旧、新实验的结果只在明确共同口径后比较。

## 产物复验与运行监督补充

分析阶段另外检查任务×实验臂×重复编号的精确覆盖，不仅检查总行数。每条运行独立核对 plan 中的初始布局、模型、加载策略和预算；核对事件日志中的工具次数、修改次数、token 累计和文档不重复注入。实际选中候选还会重新运行全部已覆盖检查，并与原回执的硬结果、页数和 finding 代码比对。分析脚本自身哈希进入分析结果。

外层监督进程意外消失时，不据此推断执行分片停止。已登记的两个分片 PID 仍然存活并继续写入结果，因此由 `tools/finalize_p2b.py` 直接附着原进程句柄监测；没有重新调用模型或重跑任何单元。进程终止观察另存，不追写原 registration 或 receipt。最终仍要求两份完整 summary、180 个独特注册单元及全部产物/合约复验。

`tools/replay_load_recovery.py` 对 P2-v1 那次真实重复加载故障进行确定性复现，使用相同已记录加载动作和相同固定后续动作，对照 strict/idempotent。该实验只证明运行时恢复分支，不加入模型效果矩阵，也不声称脚本后续动作是模型自行选择。

分析阶段确认的限制：源选择规则使开发集只校准 P1、测试集只校准 P4，声部/乐器与 split 绑定。同一测试任务的所有臂仍使用相同声部、布局和预算，能够进行配对比较；开发到测试的差异不能单独解释为作品泛化。后续版本应在作品族不跨 split 的前提下，在每个 split 内平衡声部，而不是追改本轮冻结数据。
