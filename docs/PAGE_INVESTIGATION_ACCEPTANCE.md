# 单页检查与疑点调查验收

从项目目录运行 `.build-venv/Scripts/python -m score_parts.desktop`。生成分谱或打开已有批次，选择 PDF 和页码，点“检查此页”。配置在线服务后可先预览要提交的页面，再确认上传。点选返回的提示跳至方框，鼠标悬停可读依据和核查建议。选中提示后点“调查此疑点”，可打开该次调查的证据目录。重新打开旧批次时按提示选择原始 MusicXML 或 MXL。

调查在本机重放 Verovio，从事件 ID 关联源谱表和 SVG 组，读取最终 PDF 的绘制变换，生成定位图和带色符号对照。逐页比对已记录范围内的绿色通道，再计数指定符号的彩色实心像素。无法唯一定位、像素不匹配或缺少源材料时保留“待谱务判断”。当前支持本项目原生导出的 PDF。调查报告随附源小节 XML、SVG 结构片段、最终 PDF 局部、对照图及每步记录。报告记录源谱和最终 PDF 的 SHA-256。

## 已知样例

P11 的调查从已知缺陷提示启动。旧版和修复版的区域均为自左侧 4.37% 至 15.40%、自顶部 12.03% 至 14.37%。042 的 21 条既有可见性提示中，10 小节下谱表没有可打印事件，另 11 小节的 37/37 个下谱表事件在上谱表 SVG 组内逐一找到了对应像素。这里验证的是所选疑点的定位和裁决能力。

| 样例 | 页 | 源小节 | 结论 | 复核材料 |
| --- | ---: | ---: | --- | --- |
| old | 1 | 9 | 已证实 | [记录](../output/page-investigation/old/p1-8hb_x_6f/report.json) · [最终局部](../output/page-investigation/old/p1-8hb_x_6f/final.png) · [符号对照](../output/page-investigation/old/p1-8hb_x_6f/proof.png) |
| fixed | 1 | 9 | 证据支持正常 | [记录](../output/page-investigation/fixed/p1-369p30hf/report.json) · [最终局部](../output/page-investigation/fixed/p1-369p30hf/final.png) · [符号对照](../output/page-investigation/fixed/p1-369p30hf/proof.png) |
| 042 | 1 | 8 | 证据支持正常 | [记录](../output/page-investigation/042/p1-3qqip6lu/report.json) · [最终局部](../output/page-investigation/042/p1-3qqip6lu/final.png) · [符号对照](../output/page-investigation/042/p1-3qqip6lu/proof.png) |
| 042 | 1 | 9 | 证据支持正常 | [记录](../output/page-investigation/042/p1-18qq4pbp/report.json) · [最终局部](../output/page-investigation/042/p1-18qq4pbp/final.png) · [符号对照](../output/page-investigation/042/p1-18qq4pbp/proof.png) |
| 042 | 1 | 11 | 证据支持正常 | [记录](../output/page-investigation/042/p1-v6l09oth/report.json) · [最终局部](../output/page-investigation/042/p1-v6l09oth/final.png) · [符号对照](../output/page-investigation/042/p1-v6l09oth/proof.png) |
| 042 | 1 | 12 | 证据支持正常 | [记录](../output/page-investigation/042/p1-5s1qse22/report.json) · [最终局部](../output/page-investigation/042/p1-5s1qse22/final.png) · [符号对照](../output/page-investigation/042/p1-5s1qse22/proof.png) |
| 042 | 1 | 13 | 证据支持正常 | [记录](../output/page-investigation/042/p1-2jaaev7i/report.json) · [最终局部](../output/page-investigation/042/p1-2jaaev7i/final.png) · [符号对照](../output/page-investigation/042/p1-2jaaev7i/proof.png) |
| 042 | 1 | 14 | 证据支持正常 | [记录](../output/page-investigation/042/p1-6jzulfeq/report.json) · [最终局部](../output/page-investigation/042/p1-6jzulfeq/final.png) · [符号对照](../output/page-investigation/042/p1-6jzulfeq/proof.png) |
| 042 | 1 | 15 | 证据支持正常 | [记录](../output/page-investigation/042/p1-tvt7hx40/report.json) · [最终局部](../output/page-investigation/042/p1-tvt7hx40/final.png) · [符号对照](../output/page-investigation/042/p1-tvt7hx40/proof.png) |
| 042 | 1 | 16 | 证据支持正常 | [记录](../output/page-investigation/042/p1-h9cel7fo/report.json) · [最终局部](../output/page-investigation/042/p1-h9cel7fo/final.png) · [符号对照](../output/page-investigation/042/p1-h9cel7fo/proof.png) |
| 042 | 2 | 38 | 证据支持正常 | [记录](../output/page-investigation/042/p2-i566u70b/report.json) · [最终局部](../output/page-investigation/042/p2-i566u70b/final.png) · [符号对照](../output/page-investigation/042/p2-i566u70b/proof.png) |
| 042 | 2 | 39 | 证据支持正常 | [记录](../output/page-investigation/042/p2-zrb6worc/report.json) · [最终局部](../output/page-investigation/042/p2-zrb6worc/final.png) · [符号对照](../output/page-investigation/042/p2-zrb6worc/proof.png) |
| 042 | 3 | 46 | 证据支持正常 | [记录](../output/page-investigation/042/p3-_h7bwv89/report.json) · [最终局部](../output/page-investigation/042/p3-_h7bwv89/final.png) · [符号对照](../output/page-investigation/042/p3-_h7bwv89/proof.png) |
| 042 | 3 | 47 | 证据支持正常 | [记录](../output/page-investigation/042/p3-a0jcmi6l/report.json) · [最终局部](../output/page-investigation/042/p3-a0jcmi6l/final.png) · [符号对照](../output/page-investigation/042/p3-a0jcmi6l/proof.png) |
| 042 | 4 | 81 | 证据支持正常 | [记录](../output/page-investigation/042/p4-fvdwx4b1/report.json) · [最终局部](../output/page-investigation/042/p4-fvdwx4b1/final.png) · [符号对照](../output/page-investigation/042/p4-fvdwx4b1/proof.png) |
| 042 | 4 | 82 | 证据支持正常 | [记录](../output/page-investigation/042/p4-4i5b8jav/report.json) · [最终局部](../output/page-investigation/042/p4-4i5b8jav/final.png) · [符号对照](../output/page-investigation/042/p4-4i5b8jav/proof.png) |
| 042 | 4 | 83 | 证据支持正常 | [记录](../output/page-investigation/042/p4-1c686cn9/report.json) · [最终局部](../output/page-investigation/042/p4-1c686cn9/final.png) · [符号对照](../output/page-investigation/042/p4-1c686cn9/proof.png) |
| 042 | 4 | 84 | 证据支持正常 | [记录](../output/page-investigation/042/p4-d57pmvp6/report.json) · [最终局部](../output/page-investigation/042/p4-d57pmvp6/final.png) · [符号对照](../output/page-investigation/042/p4-d57pmvp6/proof.png) |
| 042 | 4 | 85 | 证据支持正常 | [记录](../output/page-investigation/042/p4-kv_zs3p0/report.json) · [最终局部](../output/page-investigation/042/p4-kv_zs3p0/final.png) · [符号对照](../output/page-investigation/042/p4-kv_zs3p0/proof.png) |
| 042 | 5 | 107 | 证据支持正常 | [记录](../output/page-investigation/042/p5-y3cjy_sm/report.json) · [最终局部](../output/page-investigation/042/p5-y3cjy_sm/final.png) · [符号对照](../output/page-investigation/042/p5-y3cjy_sm/proof.png) |
| 042 | 5 | 108 | 证据支持正常 | [记录](../output/page-investigation/042/p5-gusc9pd4/report.json) · [最终局部](../output/page-investigation/042/p5-gusc9pd4/final.png) · [符号对照](../output/page-investigation/042/p5-gusc9pd4/proof.png) |
| 042 | 6 | 115 | 证据支持正常 | [记录](../output/page-investigation/042/p6-rs6y57bg/report.json) · [最终局部](../output/page-investigation/042/p6-rs6y57bg/final.png) · [符号对照](../output/page-investigation/042/p6-rs6y57bg/proof.png) |
| 042 | 6 | 116 | 证据支持正常 | [记录](../output/page-investigation/042/p6-zfnduoth/report.json) · [最终局部](../output/page-investigation/042/p6-zfnduoth/final.png) · [符号对照](../output/page-investigation/042/p6-zfnduoth/proof.png) |

## 独立作品的受控评测

采用 Binchois《Magnificat secundi toni》节选 P2，第 1 页第 4 小节。三次调查均给定同一疑点。缺陷样本在 SVG 检查完成后、转换为 PDF 前移除了该小节符号，正常样本保留重合声部，第三个样本仅提供最终 PDF。测试脚本在运行检查前写出构造标签。开发期间曾用首小节隐藏谱表构造缺陷，但两版都显示休止符，该构造未作为缺陷计入。第 4 小节的重合声部参与了判据调试，本表属于开发回归。[构造标签](../output/page-investigation/controlled/labels.json) · [重建脚本](../tools/evaluate_page_investigation.py)

| 指标 | 规则单独 | 规则加疑点调查 |
| --- | ---: | ---: |
| 已确认的构造缺陷 | 0/1 | 1/1 |
| 将正常小节判为缺陷 | 0/1 | 0/1 |
| 有源材料的两例返回正确页、小节和局部 | 0/2 | 2/2 |
| 缺少源材料时返回待判断 | 无此裁决 | 1/1 |

本机单次额外调查耗时依次为 3.845 秒、3.368 秒、0.087 秒。三例候选试排次数均为 0。两种检查共享同一份对应 PDF；这里统计新增确认的缺陷，并未测量无人提示的逐页检出率。[结果及各例报告](../output/page-investigation/controlled/results.json)

独立作品目前没有谱务人员测试前封存的逐页标签。既有三组人工盲评按整份声部选择排版，逐页识别率仍待独立评测。[人工盲评记录](../output/first-export-20261127/review/盲评记录.md)

## 交互与重放

使用《Vier Lieder》正式与排练 PDF 实测切页、换版、请求中撤回及无配置的本地查看。网络响应采用模拟返回，页面、区域绘制、归档与本地音乐调查使用实际文件。真实在线视觉模型在这些页面上的首轮发现率尚未测量。[交互记录](../output/page-investigation/desktop/interaction.json)

可在项目目录用 `.build-venv/Scripts/python -m score_parts.investigation <report.json> --output <新目录>` 重放任一报告。规则硬错误仍需重新导出并通过交付检查。单页截图或未能匹配实际 PDF 的渲染结果不足以裁决缺音。
