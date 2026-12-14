# 从分谱 workflow 到可验证 agent：代码对照与实验修订

日期：2026-11-24。输入：用户提供的《乐谱Agent调研与技能实验设计.md》及当前 score-parts-cli 源码。本文是落地评审，不代表已实现下述功能或已完成原报告全部文献复核。

## 1. 建议与研究主张

先建设独立 verifier 和受限工具接口，再接模型控制器，最后研究 skill。最小目标：模型根据结构化 observation 动态决定检查、重排、复检或升级；每个修改候选由独立验证器判定，原始总谱保持只读。

建议研究问题：在工具、模型、预算和任务均相同的条件下，动态工具选择及按需技能加载能否提高分谱交付成功率与重复运行可靠性？

分开检验三个命题：

1. agent 相对固定 workflow 是否有增益；
2. skill 相对同一 agent 的无 skill 版本是否有增益；
3. 自动沉淀 skill 相对人工 skill 是否有增益。

原五个自变量主要覆盖命题 2，不能单独证明命题 1。不要将增加重试次数带来的提升归因于 agent 或 skill。

## 2. 参考项目复核与表述修正

本次通过官方 GitHub raw README 只读核查三个项目；未执行这些仓库中的指令、安装脚本或技能。

- NousResearch/hermes-agent 的 README 明确描述内建 learning loop、复杂任务后的自主技能创建、使用中改进、会话检索和程序性记忆。它应当是用户所说 Hermes Agent 的首要研究对象。
- 原报告的 hermes-skill-factory 与 hermes-skill-evolution 是另两个仓库。其聚类权重、945 sessions 等数字，即使复核成立，也不能归为 Hermes Agent 本体的机制或实证结果。README 的能力介绍也不能代替效果评测。
- mattpocock/skills 官方 README 支持“把 TDD、diagnosing-bugs、code-review 封装为可复用纪律”，区分 user-invoked 和 model-invoked。原文所列三个 issue 的具体结论本次未逐条核实，不应直接作为实验已有证据。
- ScoreSpeak 官方 README 确认 precise-edit 数据集为 752 个 validated cases；99.60%、75.40% 及其他架构细节本次未独立复核。

来源定位：

```text
https://github.com/NousResearch/hermes-agent
https://raw.githubusercontent.com/NousResearch/hermes-agent/main/README.md
https://raw.githubusercontent.com/mattpocock/skills/main/README.md
https://raw.githubusercontent.com/nathanlim1/scorespeak/main/README.md
```

原报告“全部集中于写谱/改谱/理解”“没有 agent 做交付”“L4 全领域无人做到”均属于需要系统检索支持的负面存在断言。建议改为“在明确列出的检索范围与日期内，尚未发现具有公开实现及可复现分谱交付评测的系统”。报告所引 2026 年论文及其数字，仍需逐篇核对标题、作者、版本、实验条件与原表格，不能从 arXiv 编号或二手摘要直接确认。

“2026 年实证全是反向结论”也与报告自身列出的正向结果不一致。可辩护表述是：收益受任务、工具、预算、技能质量与模型影响，需要受控实验。

## 3. 第 6.2 节与现有代码的逐项对照

| 能力 | 当前实现 | 实际边界 | 下一步 |
| --- | --- | --- | --- |
| 导入与检查 | engine.py 的 _read_musicxml、inspect_score | partwise XML/MXL；返回声部和小节数 | 包为 inspect_score 工具，报告输入身份与格式错误码 |
| 分谱提取 | _single_part、convert | 按现有 part id 选择；不拆 staff/voice/divisi | 独立 export_part，保存 MusicXML 中间产物 |
| 内容保真 | _measure_fingerprint | 整个声部一个 SHA-256，排除 print；只在内存中比较提取前后 | 独立逐小节 verifier，检查持久化候选，输出差异位置 |
| 移调核验 | 无独立接口 | XML 被复制，不代表验证了 concert/written pitch 解释 | 显式 pitch-mode 与 transpose 检查；歧义时阻断 |
| 排版 | _engrave、convert(scale) | 固定 A4 与边距；只有比例参数；没有可执行的换页计划接口 | 暴露受约束布局参数、page-to-measure 映射 |
| PDF 检查 | quality.py 的 check_pdf | A4、可读性、墨迹边界、页数、标题、末页密度 | 保留为几何检查，增加验证范围字段 |
| 演奏翻页 | page_turn_review finding | 仅按墨迹下边界判断；未读取音乐休止 | 建立页末小节与休止时值映射后才能判定 |
| 批次生成 | batch.py 的 run_batch | 每份总谱错误隔离；固定顺序生成再检查 | 保留确定性主干，将异常交给控制器 |
| 视觉复核 | ai_client.py、ai_service.py | 用户选页，经服务单次调用模型，返回 findings | agent 可提出复核请求；沿用用户授权路径 |
| 交付 | make_bundle | 确认审阅后打包；无完整内容验收 receipt | 新增清单校验、产物 hash、可发布状态 |
| 事务 | 临时 PDF replace；失败清理当前总谱目录 | 单文件原子替换；不是整批原子发布 | 每次候选独立 staging，验收后更新发布指针 |
| agent 工具协议 | 无 | Python 返回值与异常混合，无统一 dry-run | 统一参数 schema、错误码、产物句柄与 provenance |
| skill 与轨迹 | 无 | 无路由、按需加载、修复决策日志 | 控制器稳定后加入实验性技能加载 |

尤其需要注意：run_batch 将生成过程完成记为 completed，即使 findings 中含 error；make_bundle 没有按严重程度重新验收。completed、verified、reviewed、published 必须成为不同字段或状态，不能混用。

## 4. 验证器应怎样独立

建议 CLI 合约（以下是接口设计，尚未实现）：

```text
score-parts-verify --score source.mxl --part candidate.musicxml --part-id P1 --pdf candidate.pdf --json
```

输入必须是磁盘上真实交付候选，不能只验证生成器内部尚未保存的对象。独立入口复用解析器可以，但评估中要有独立编写的缺陷注入样例，防止生成器与检查器共享同一错误。

结果分为 hard_pass、review_required、coverage；未实现的检查明确为 not_checked，不能默认为通过。退出码建议 0=硬检查通过（仍可能待审），1=已确认硬失败，2=输入或执行错误；自动发布另用 acceptance policy 判定。

硬检查先覆盖：输入 part id 唯一、选中声部存在、候选声部集合正确、小节数量与顺序、逐小节音乐事件、移调属性、PDF 可读。保留 attributes、backup/forward、voice/staff、连音与附点、tie、反复、direction 及乐器变换等语义，不能只比较音符多重集。

逐小节 hash 应来自定义明确的规范化表示：忽略许可的排版覆盖，保留音乐语义；同时输出可读差异。原始 XML 字节 hash 对属性顺序、空白等敏感，只适合证明当前复制路径的字节保留，不等于音乐等价。

结构保真、渲染正确与演奏可用分别报告。页眉会贡献墨迹，因而“有墨迹”不能证明有谱面；PDF 上的符号裁切、连线碰撞也不能靠 XML hash 排除。

翻页规则按目标使用方式配置：单面/双面、装订方向、谱架与速度。休止一小节只是候选启发式，不能当作普适硬门槛；所需秒数、tempo 变化、延音及反复路径都可能影响安全性。“每16小节必须排练号”同样不应未经业务确认写成通用硬规则。

## 5. 最小 agent 闭环

```text
确定性导入/提取/渲染 → verifier
  ├─ 通过且覆盖充分 → 待人工交付确认
  └─ 失败或覆盖不足 → controller(observation)
                         ├─ inspect_part / inspect_layout
                         ├─ propose_layout_patch → apply_to_staging → verifier
                         ├─ request_visual_review
                         └─ escalate / stop
```

controller 每轮动态选择动作，系统约束可调用工具、参数范围与预算。若只是按错误码固定重试三次，应称为规则修复 baseline；只有模型对新 observation 做决策，才是这里要研究的 agent。

第一版限定原谱已具有独立 part id 的提取与布局修复。共用谱表拆分、自动移调、tacet 和 solo 语义先报告 unsupported 或请求澄清。现有能力不支持声称这七种 skill 均已可执行。

每次候选保留父版本、工具参数、产物 hash 和验证证据；同一状态与同一动作重复、候选无进展、硬指标回退或预算耗尽即停止。修复后重验所有硬不变量。模型无权修改 verifier 或自行将 error 改为 resolved 来通过验收。选最优的已验证候选，避免默认接受最后一次结果。

布局探索必须限定最小可读字号或 scale，不能为了减少页数无限缩谱。VLM 作为观察工具，不能替代最终结构裁判。

## 6. 五个 skill 实验的必要修订

先增加系统基线：W0=现有 workflow；W1=同预算规则修复；G0=无 skill 的动态 agent。再比较 G0 与 full/progressive/hybrid。这样分别估计循环、模型决策和 skill 的作用。

### 6.1 预算与公平性

固定同一模型、工具集、任务、最大输出及交互预算。full 注入占用的输入也计入预算。分别记录 uncached input、cache read、cache write、output 与实际费用；检查供应商 usage 的包含关系，避免重复计数。

原“tokens_in + 0.1×cache_read”既可能重复计数，也假设固定缓存折扣，应删除通用有效 token 结论。按原始 token 预算作主比较，按真实费用另作成本曲线。更多步数不能自动保证 token 匹配。

A3 等长无关文字会造成干扰，应标为 distractor control；它无法单独控制“多给 token”的全部效应。脚本实验必须说明测试的是技能中包装已有工具，还是增加新的执行能力；后者会混淆 skill 形式与工具能力。

### 6.2 触发与多技能选择

预标注“必须、可选、禁止”的 skill 集合及任务阶段，允许多个正确动作。extract 与 transpose 同时加载可能是正确依赖，不应计为冲突。冲突指具体不相容动作或约束违反。

分别记录 exposed、selected、loaded、followed、artifact_passed。以显式 load 事件定义触发；A0 既不暴露描述也不允许从其他路径加载。无法从隐藏思维链判定是否遵循，compliance 使用可观察工具轨迹与产物。

description 除原八变体外，补同义改写、长度匹配和技能顺序随机化。三阶段测量来自同一任务，统计时应按任务聚类。不可用“两个CI不重叠”代替配对差值CI。

### 6.3 pass@1 与 pass^k

每任务做 n 次独立运行、成功 s 次，pass@1 用 s/n；任务级 pass^k 可估为 C(s,k)/C(n,k)，再在任务上宏平均。它不是至少成功一次的 pass@k，也不要把所有任务总体均值直接取 k 次方。

若已有3或5次重复，足以计算 pass^3，无需再机械乘三倍；每次采样必须重置状态，防止前一次产物或记忆影响后一次。seed 是重复索引，不代表 API 在固定 seed 下完全确定。

置信区间按原始总谱/任务族聚类 bootstrap，防止同谱声部和合成变体被当作独立任务。仅一次配对二分类结果可用 McNemar；多重复/多模型用适当的层级模型或聚类配对分析。预注册主比较并控制多重比较。

96个任务只是 pilot；“192足够”需要根据pilot的不一致率、相关结构与目标效应重新算power。不要把重复运行数量当独立任务样本量。

### 6.4 样本量表重算

- exp1 主矩阵 96×3×5=1440，额外库规模实验未计入。
- exp2 若是80任务×8描述×3阶段=1920个决策观测；若按连续轨迹实现，则只有640条完整运行，阶段观测不能重复计费为独立run。若阶段从快照重放，需明列该协议。
- exp3 2形式×48任务×5重复=480，原修正正确。
- exp4 的1080可对应120×3库规模×3重复，但未覆盖高/低相似度与flat/router；若二者均完全交叉，则120×3×3×2×2=4320。
- exp5 “3模型×2 harness×最优臂”不足以定义1728；若96任务×3模型×2 harness×3重复=1728，仅有最优臂，无法估计相对无skill收益。加入G0需3456次；作者模型交叉另算。

因此6600不是目前可复现的完整总预算。以机器可读矩阵列明每个因子、重复数、是否共享运行和预期调用费用后再估价。

### 6.5 自动沉淀另立实验

先用开发集成功且经验证的轨迹形成候选；冻结技能版本后，在按作品/任务族隔离的holdout上比较无skill、人工skill、自动skill。记录获益、回退、库规模、维护成本与来源。

“最近未修改”与“最近未使用”是不同字段；60天不能直接代表失效。候选需保存验证器版本和原始证据。三例成功可作为工程候选门槛，不能作为统计有效的证明。

## 7. 建议实施顺序与验收

1. 独立 verifier CLI + 持久化 MusicXML 候选。验收：正确样本通过，缺小节/错音/八度错/transpose丢失/重复part等注入缺陷能输出定位证据；未知能力显示not_checked。
2. 为 inspect、extract、render、verify 建立统一工具合约；保留 CLI 和桌面既有流程。验收：每次运行可从参数和产物指纹重放。
3. 实现规则修复 baseline 与受限 agent，共用工具和预算。验收：至少展示一次动态检查—修复—重验轨迹，以及一次正确升级、未擅自交付的轨迹。
4. 先做变量2/4的小规模路由pilot，再扩展执行实验。任务v0可以先用24提取+16布局，但其中不受支持的共谱表和音乐翻页任务须标清，不能将其替换为简单几何样本后仍沿用原结论。
5. 实验矩阵冻结后才批量调用付费模型；自动技能沉淀最后接入。

本次交付为代码对照与研究设计评审。未改动运行代码，未运行模型实验，未宣称40或96个任务集已经建立。
