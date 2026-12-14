# 分谱交付判据与排版生成方案

2026-11-26。适用范围为当前试点的 partwise MusicXML 输入和 A4 分谱。目标场景是纸谱排练。谱表物理尺寸、页边距、是否双面打印及乐手如何翻页，应按交付对象配置。

## 现有证据

| 试点现象 | 生成侧 | 判别侧 |
| --- | --- | --- |
| ActorPrelude 长号 P11 第 9 小节不可见 | 总谱的隐藏谱表标记传入独立分谱渲染。源码修复后可见，修订包待交付。 | XML 保真通过，旧版 PDF 检查漏报。需要验证小节的有效可见范围，并核对最终 PDF 绘制。 |
| ActorPrelude 中提琴 P20 末页过空 | 缩放 65 已能生成一页候选。还有行距、音符间距和换行位置等候选动作可验证。 | 稀疏提示已命中。人工仍需比较两版实际谱表高度、密度和翻页条件。 |
| 规则停止后还有达标候选 | 28 个稀疏样本中规则通过 20 个。8 个失败中有 4 个可用未试参数达到检测目标。 | 网格复验衡量的是几何和结构检查。人工接受率待测。 |

## 交付 Rubric v0

每项记录谱例、声部、小节序号、印刷小节号、页码、预期、观测、严重程度与证据。预期小节序号用于稳定定位，印刷编号用于乐手核对。维度结果分别记为通过、失败、待人工判定或不适用。内容或可见性失败阻断普通交付。人工复核处理演奏语境和自动检查无法覆盖的疑点。

| 维度 | 判定 | 首期取证 |
| --- | --- | --- |
| 身份与内容 | 声部及移调标识正确，源谱中的音符、休止、时值、调拍号及演奏标记保持 | 源到提取 XML 的独立比较。标记移调或共谱表归属有歧义的情况。 |
| 可见性与覆盖 | 必须可读的小节和必要谱面元素实际出现在页面，休止合并仍正确覆盖原小节范围 | 导出源小节到渲染页、行和谱表的关联。检查继承隐藏、裁切和映射异常。抽查对应的最终 PDF 区域。 |
| 印刷与可读性 | 实际谱表高度、边距、音符间距合适，标题与排练标记清晰，关键符号不相遮挡 | 从最终页面测量毫米值与边距。碰撞疑点按页和区域呈现。 |
| 翻页与导航 | 分页与使用方式匹配，休止时间、换乐器或弱音器、divisi 等与翻页位置相容 | 小节到页的映射，解析适用的速度及休止信息。复核时按装订、翻页方式和演奏语境判断。 |
| 页面均衡与交付 | 页码、声部名、文件和报告对应。末页疏密、页数和换行合理 | 页数、谱行数量、实际占用等可自动提示。对合适的留白和减少页数后的拥挤做人工对照。 |

建议以 MOLA 和合作乐团或出版社的交付要求配置评分场景。MOLA 将 7.5 mm 作为分谱谱表的可读参考。新加坡交响乐团推荐印刷谱表 7.5–8 mm，并给出约 4 秒的理想翻页时间示例。具体阈值按印刷尺寸、乐器和使用场景登记。American Composers Alliance 的制谱指南允许为翻页保留留白。MuseScore 和 Dorico 的资料用于梳理生成器应支持的版面操作。

## 生成与复验顺序

1. 以修订版桌面包复测 P11。在渲染副本中处理已确认的总谱布局属性，保持源谱和候选音乐内容。增加单谱表和多谱表、全小节休止、故意隐藏及跨页对照。对 SVG 中出现的谱表检查实际可见状态。针对 SVG 到 PDF 的转换，再检查目标区域的最终输出。元素 ID、合并休止和无法建立映射的输入分别用样例验证。
2. 先让当前 Verovio 生成链提供单声部版面配置。近期复用已有缩放与边距，实测谱表高度。随后用样例验证行距、音符间距与指定换行或分页的可控性。多小节休止作为后续确定性动作，须保持时值、计数与排练标记等边界。每次生成都保留原候选，持续复验。
3. 候选排序先应用内容与可见性门槛，再比较可读性、翻页与页面均衡。按声部展示原版和候选及变化，人工确认后应用。P20 先比较原始两页和缩放 65 的一页，记录最低可接受谱表尺寸及拥挤处。
4. 以已知错误及正确反例校准检查器，再以独立作品复核。分别登记严重缺陷漏报、正常谱误报、人工接受率、人工返工和新引入问题。遇到现有动作无法修复的复现缺陷，先用相同 MusicXML 在 MuseScore 或 Dorico 中诊断，并核对差异属于导入、排版还是 PDF 转换。后续引擎评估按已证实的缺口安排。

Agent 对照沿用同一 Rubric，使用相同候选历史和渲染预算。确定性续搜在两次额外渲染内已找到四个可恢复难例中的三个检测达标候选。人工判断哪些候选可交付后，可以测量模型带来的额外可用候选。

参考资料：[MOLA 制谱指南](https://mola-inc.s3.eu-west-1.amazonaws.com/files/mola3/MOLA-Guidelines-for-Music-Preparation.pdf)、[新加坡交响乐团制谱指南](https://web-assets.sso.org.sg/documents/SSO-Music-Preparation-Guidelines_Updated2023.pdf)、[American Composers Alliance 制谱指南](https://composers.com/pages/score-preparation-guidelines)、[MuseScore 版面与行距](https://handbook.musescore.org/en_gb/formatting/pages-and-vertical-spacing)、[MuseScore 多小节休止](https://handbook.musescore.org/notation/rhythm-meter-and-measures/measure-and-multimeasure-rests)、[Dorico 分谱布局](https://www.steinberg.help/r/dorico-pro/6.2/en/dorico/topics/setup_mode/setup_mode_layouts_c.html)、[Verovio 布局选项](https://book.verovio.org/advanced-topics/layout-options.html)、[Verovio SVG 结构](https://book.verovio.org/interactive-notation/css-and-svg.html)。
