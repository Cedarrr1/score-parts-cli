# P2 受控评测协议

日期：2026-11-24。数据版本：`benchmarks/p2-real-v1`。定位：探索性真实作品片段 pilot，先验证路由，再比较固定预算执行；不能据此宣称音乐交付或 skill 效果已成立。

## 数据来源与分组

上游：OpenScore/StringQuartets，固定提交 `2614b0b2958dd1ce3f52e172a43e5f4d0e29570f`。上游 README 明确谱面以 CC0 发布，原 LICENSE.txt、README、CITATION 已随数据保存。

选取 Beethoven Op.18 No.1、Haydn Hob.III24、Mozart K.387、Schubert D.703、Mendelssohn Op.12、Borodin No.1 六部作品，以该预选顺序交替划分开发/测试。作品的所有声部、变体和路由案例进入同一 split；三个作品族开发、三个作品族测试。

原生 MSCX 经本机 MuseScore4 4.7.5 全谱导出为 MusicXML，再截取每声部前 24 个有序小节。没有添加、删除或修正截取区间内部的音乐事件。截断处可能有未闭合连线，数据是提取测试片段而非完整演出版。验证基准为冻结的导出片段，不是对历史版本的专业校勘。

共 18 个执行任务：每部作品 P1、P4 提取，以及 MISSING 声部拒绝。共 48 个路由任务：每部作品八种技能组合/不支持的请求。没有把真实提取结果伪装成几何修复收益；后续布局执行集需另行标注可行目标并注册。

`provenance.json` 保存原生、完整导出和片段哈希、上游位置、提交、许可证、转换软件及工具哈希。原生和全谱导出的获取缓存位于 `tmp/p2-sources`；模型只接收现有受限工具返回的任务信息和观察。

## 冻结与验证

`freeze.json` 固定数据文件集合、内容哈希、运行时代码和技能文件、工具 schema 及默认预算。执行/路由入口在创建结果目录、构造 API 适配器和发起请求前验证；数据或 harness 漂移会中止。冻结文件自身 SHA-256 进入 experiment.json，不能把重新生成一个 freeze 当成原冻结集。

```powershell
score-parts-bench validate --dataset benchmarks/p2-real-v1
```

`tools/build_p2_dataset.py` 从固定来源缓存生成新的未冻结数据目录，禁止覆盖旧集。导入后使用 `score-parts-bench freeze --dataset <新目录>`。不允许在已使用的测试集上修改标签或调参后继续报告为同一次实验。

## 实验顺序与主比较

1. 开发集离线检查：workflow、rules，9 任务，各一次。
2. description 开发比较：D1/D2/D3，三技能库，首八个开发路由任务，各一次，共 24 次请求。技能正文、references、工具固定；不测新增技能能力。
3. 按开发集 exact-set accuracy 最大、其次 macro-F1、最后 D1/D2/D3 固定顺序选择描述；将选择和开发结果哈希另存后才访问测试集。
4. 冻结测试路由：24 任务，选定描述，三技能库，各三次，共 72 次请求。单技能 oracle 条件可另行运行，不能混入自主选择指标。
5. 同预算执行：9 测试任务 × workflow/rules/agent-none/agent-progressive × 三次 = 108 次运行。两 agent 使用同一选定描述、模型、非思考配置、12 次工具、3 次修改和 16,000 累计 tokens 上限。确定性 baseline 共用相同工具/初始布局，未用预算不人为填满。

运行配置采用 DeepSeek Responses、deepseek-flash、reasoning.effort=none、store=False、SDK retries=0。凭据只在进程环境中，不写脚本或结果。每次运行新会话、新目录，不覆盖历史结果。

```powershell
score-parts-bench routing --dataset benchmarks/p2-real-v1 --output output/p2-v1/routing-development --split development --libraries three --limit 8 --repeats 1
# 用另存的选择结果替换 D1
score-parts-bench routing --dataset benchmarks/p2-real-v1 --output output/p2-v1/routing-evaluation --split evaluation --libraries three --descriptions D1 --repeats 3
score-parts-bench execute --dataset benchmarks/p2-real-v1 --output output/p2-v1/execution-evaluation --split evaluation --description D1 --repeats 3 --token-budget 16000
```

## 统计与费用

路由报告每技能 TP/FP/FN/TN、precision/recall/F1、macro-F1、exact-set accuracy、请求错误。路由只测选择与文档加载，不测操作遵循或交付质量；路由 trace 保留提示、工具、返回动作、usage 和无凭据模型配置。

执行报告任务宏平均 pass@1、pass^3、配对收益/回退和作品族聚类 bootstrap CI。三次重复足以计算 pass^3；不是 pass@3。输入拒绝是系统前置校验，必须与模型主动升级区分；有效提取子集另行报告，避免拒绝任务掩盖模型执行失败。

`--prices rates.json` 支持 input/cached/output 每百万 token 美元费率，记录为按所给费率估算，不是账单。未给定时 cost_usd 保持未知。DeepSeek 当前有峰谷价格，本轮可在另存分析中依据实际 usage 给出峰谷估算区间；没有账单不得称实际扣费。缓存写入未返回时保持未知，不能重复计费。

## 解释边界

六部公开四重奏片段不代表管弦乐总谱；仅三个 held-out 作品族，CI 探索性很强。公开谱源可能进入模型训练，不声称训练数据无污染。路由复用了意图模板与不同作品上下文，不代表未见意图泛化；标签尚无独立双人复核。开发路由仅八个案例，一次重复，描述选择不稳定，应作为下一轮扩样依据。

旧 pilot-v0、旧 DeepSeek 验收样例只作开发参考，不纳入 P2 测试结果。P3 音乐性翻页、共谱表、移调、桌面闭环和自动技能沉淀均不在本轮实现。
