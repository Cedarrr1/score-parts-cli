# P2e：修复交付接口后的同期预算政策实验

2026-11-25，开发机制探索。先完成诊断和接口工程验证，再注册并执行，最后形成架构判断。P2d原runtime归档docs/baselines/p2d-runtime.zip，原数据/日志/回执/freeze/研究脚本不改写。

## 固定因素与四条件

全部12个development任务、四作品族、三次重复，共144新单元，种子20261125按任务/重复交错，至多4 worker。每条件修复18、初始控制6、有限布局不可满足12。

| 条件 | 知识 | 主预算 | 共同外层上限 |
| --- | --- | --- | --- |
| none-tokens | 无 | 累计输入输出16k | raw64k、领域12、修改3、控制21 |
| full-tokens | 全量预载 | 累计输入输出16k | 同上 |
| none-economic | 无 | USD0.0048 | 同上 |
| full-economic | 全量预载 | USD0.0048 | 同上 |

所有条件history_state、D2、strict、估算器v2，finish/no_progress/重复修改不变。none/full同样8个schema；full不提供load_skill/load_reference，知识保留在现有system+状态卡（不暗中去重）。参数类型和枚举不删。所有条件的资源字段结构相同，显示当前预算政策、原始token余额与政策美元余额；token模式的美元余额只观测，不限制。预算可见性是政策的一部分，不声称纯离线计价效应。

## 计量政策

官方HTML与价格/知识/spec哈希位于docs/p2e-specs。固定峰值权重input .30/cached .006/output1.20 USD每百万tokens；cap .0048按16k全未命中输入锚定，非按模型结果选择。下一请求全部输入按未命中预留，并至少预留256输出；max_output<=1024且受剩余token/费用限制。返回后按真实缓存计费；实际原始/费用超限均在任何工具、finish或escalate之前停止。缺失/非法usage禁止动作。保守预估可能余钱停止，分类单列。

冻结政策USD不是实际发票；半/中心/双cap只对已观察请求前缀作敏感性，不预测停止后的新请求、命中或成功。不得加入预算≥最短请求数×平均成本的硬断言。

## 指标与验收

主报告修复成功economic−tokens，分别在none/full内配对；同时给每政策full−none和交互。次报告修改启动、六任务三次均成功、T_first/R_first（无修改null）、控制成功/不必要修改、主动正确升级、详细停止原因、请求用途、逐请求输入/本地字节、累计输入输出缓存、政策费用和耗时。四族聚类bootstrap10000、种子20261125仅探索性，不作统计非劣、广泛泛化或技能价值裁决。

必须全144格无缺失/重复/额外；实际模型输入从事件重建候选/知识/尝试布局/资源/费用/动作记忆/工具/上下文；usage及USD独立复核、超限后无动作；源哈希、XML/metadata/实际PDF独立oracle与fresh覆盖验证；未审阅未打包无ZIP；凭据零落盘。原始错误保留，不自动重跑。

注册冻结runtime、所有脚本、模型配置、知识、价格和精确顺序；独占start和持久化监督退出码。命令：.venv/Scripts/python.exe tools/run_p2e.py register；.venv/Scripts/python.exe tools/supervise_p2e.py experiment。凭据仅临时进程环境。

## 决策边界

原控制门槛不事后放宽。结果仅选下一单因素研究或候选架构，不自动部署full/经济政策，不以单次结果终止技能线。旧none/full不拼入新矩阵。数据为已查看开发作品且P1与split绑定；新平衡声部留出、更多模型/harness、P3均不在本轮实施范围。
