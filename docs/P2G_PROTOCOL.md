# P2g 协议：失败签名分派与共享修复流程

2026-11-25。状态：机器规格已冻结，在线前再登记实现、分析、数据及排程。只做已查看 development 的探索，不改变生产默认。

## 目标与共同流程

比较 routed、rules、model、rule_once_then_model 四种修复策略。所有臂由执行器自动提取并初始渲染，渲染自带验证，两次领域调用和耗时均计入总量；不占修复决策或模型请求。所有模型看到相同 none 系统提示、八工具、真实操作历史和 history_state。前置证据跨臂比较只排除各自执行时间戳，实际模型输入审计不排除任何字段。不注入技能、不优化 schema、不调整缓存准入。

预算为累计16k输入输出、12领域调用、3修改、21修复决策。规则和模型决策都占修复决策，controller_calls只记录真实API请求；状态卡的剩余控制请求字段在此新控制器下表示剩余修复决策，明确记入新协议。规则零token但不享有额外修改额度。API客户端仅在进入模型阶段时创建；运行器统一检查源/候选指纹及最后复验。

## 分类与分派

只读取当前候选的覆盖验证：验证缺失/执行错误/硬失败→verification_failed；除page_turn_review外无finding→satisfied；未知finding→unsupported；仅E_PAGE_LIMIT→page_only；仅edge_ink/tight_margin/sparse_last_page→geometry_only；两类并存→mixed。原任务难度、expected、穷举校准均禁止给控制器。

routed初始page_only走规则、geometry_only/mixed走模型，主体固定不反复路由；未知或硬失败停止升级，已满足由运行器完成。rules/model分别处理全部支持的未满足目标。顺序臂只尝试一次成功规则修改，未达标后交模型，候选、预算、动作记忆和no_progress全部继承。若先触发保护则停止，不绕过保护。

规则候选序列冻结为旧策略：edge_ink/tight_margin时70/15→70/18→65/18，否则65/12→60/12→60/15；略过已尝试布局，从当前最佳候选派生。两次无进展/重复动作保护保持。规则候选耗尽、三次修改耗尽不是九组布局无解，也不是主动正确升级。真实产品无外部穷举见证时不宣称不可满足。

## 完成契约与错误

每次工具结果后先检查验证与目标，达标则运行器verified_complete，不再付费让模型finish，仍需要人工审阅。模型未达标finish最多一个反馈周期，第二次拒绝停止；明确escalate与运行器预算/保护停止分开记录。

最终产物重新读盘验证，硬失败不得交付；模型缺配置/用量/非法调用和工具失败保留错误，不自动重试。在线的实际超限动作不得执行。源谱、回执、审阅和打包边界沿用原规则，实验不创建交付ZIP。

## 实验与冻结

现有12开发任务×4策略×3重复=144全新单元。同任务同重复条件随机顺序，seed20261125，四worker。模型沿用P2f的deepseek-flash、Responses、reasoning none、store false；同别名不保证相同供应商内部权重。价格仅核算输入0.30/缓存0.006/输出1.20美元每百万；不向模型显示金额卡，不设本轮费用准入变量。

先进行无API离线签名诊断及回放，再跑完整测试；所有通过后登记current runtime、P2f归档、规格、脚本、数据、诊断与排程哈希，执行中拒绝漂移。旧记录不重写，不拼接历史成功率、不补跑失败。

每臂共享自动前置与结束，因此结果是新完整流程对照，不能独立归因前置或结束的收益。历史12任务可观察签名为page_only4、geometry_only3、mixed3、satisfied2，和任务难度不同；新签名仍以本次实际验证为准，旧分布仅用于检查。

## 统计与阶段门槛

主指标为可行修复的独立产物成功；routed对顺序臂为直接比较，两者另对rules/model。按任务重复配对，四作品族聚类10000bootstrap，seed20261125，探索性区间。不能把R当外生变量或重复数当独立作品。另按初始签名和原难度分层，报告任务三次全成功、修改启动、首次修改缺失、费用/每成功成本、缓存、总请求、决策、延迟、控制回退、运行器完成/模型升级/保护停止。

工程门槛：144矩阵、实际输入及候选源保真、预算账目全部审计通过，无错误完成、无自动交付。混合策略只有成功数严格高于两个单一基线、初始控制全通过且零修改、修复层每成功费用不高于纯模型，才列为新留出候选；零成功的每成功成本为null。未达到门槛保留负结果，不改任务追结果。即使达到也不切默认，新作品族与平衡声部留出仍必需。

## 接口与交付

score-parts-agent --controller repair --repair-strategy routed|rules|model|rule_once_then_model；Python run(controller='repair',repair_strategy=...)。仅none技能，修复控制器固定history_state与有界finish契约；旧控制器默认行为保留。新receipt有repair_strategy、initial_signature、completion_actor、repair_decisions，事件记录分派/签名演变/交接及资源快照。

输出output/p2g/development，证据docs/p2g-evidence。完成文档包含结果、失败轨迹、核算费用及适用边界；本轮不做桌面/P3/新留出/技能内容/缓存预测部署。
