"""Build a local gallery and verify/package the final demonstration artifacts."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

from PIL import Image
from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "demo-assets"

PAGE = r'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>AI 谱务助手 · 面试演示素材</title>
<style>
:root{--ink:#18334d;--muted:#536b81;--teal:#087f83;--line:#d7e1e9;--bg:#f4f7fb}
*{box-sizing:border-box}html{scroll-behavior:smooth}body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.7 'Microsoft YaHei','Segoe UI',sans-serif}
header{background:#fff;border-bottom:1px solid var(--line)}.wrap{max-width:1380px;margin:auto;padding:32px 36px}
nav{display:flex;align-items:center;justify-content:space-between;gap:24px}nav a{font-size:14px;margin-left:22px}.brand{font-weight:700;color:var(--teal);font-size:20px}
a{color:var(--teal);text-decoration:none}a:hover{text-decoration:underline}.tag{display:inline-block;background:#e9f6f4;color:var(--teal);border-radius:20px;padding:5px 15px;font-size:14px}
h1{font-size:46px;line-height:1.3;margin:20px 0}h2{font-size:28px;margin:0 0 10px}h3{font-size:19px;margin:0 0 8px}p{color:var(--muted);margin:10px 0}.hero{padding:48px 0 28px}.hero p{max-width:1000px;font-size:18px}
.facts{display:flex;gap:16px;flex-wrap:wrap;margin:28px 0 0}.fact{background:#fff;border:1px solid var(--line);padding:16px 25px;border-radius:14px;min-width:180px}.fact strong{font-size:29px;color:var(--teal);margin-right:10px}
section{margin:44px 0}.section-intro{margin-bottom:20px}.figure,figure{margin:0;padding:14px;background:#fff;border:1px solid var(--line);border-radius:16px;overflow:hidden}figure img,.figure img{display:block;width:100%;height:auto;border-radius:8px}figcaption{padding:14px 8px 4px;color:var(--muted);font-size:14px}.links{display:flex;gap:24px;flex-wrap:wrap;margin:14px 4px;font-size:14px}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:22px}.note{padding:22px 25px;background:#fff5e3;border:1px solid #ead4ab;border-radius:14px;color:#775222}.note p{color:inherit}.script{background:#fff;padding:28px;border-left:5px solid var(--teal);border-radius:12px}.script p{color:var(--ink)}footer{border-top:1px solid var(--line);font-size:14px;color:var(--muted);padding:20px 0 40px}code{font-family:Consolas,monospace;font-size:14px}
@media(max-width:800px){.wrap{padding:20px}.grid{grid-template-columns:1fr}h1{font-size:32px}nav{display:block}nav a{display:inline-block;margin:10px 14px 0 0}.hero{padding-top:30px}}
</style></head><body>
<header><div class="wrap"><nav><span class="brand">AI 谱务助手 · 面试作品集素材</span><span><a href="#workflow">工作流程</a><a href="#demo">运行演示</a><a href="#architecture">系统框架</a><a href="#talk">讲解话术</a></span></nav></div></header>
<main class="wrap"><div class="hero"><span class="tag">实际运行截图 + 当前实现图解</span><h1>从结构化总谱<br>走到清晰可检查的分谱交付</h1><p>面向乐团谱务人员，连接声部选择、批量生成、本地检查、人工审阅和打包交付。点击图片可以打开高清原图；图解另附可编辑 SVG。</p>
<div class="facts"><div class="fact"><strong>4</strong>份分谱</div><div class="fact"><strong>8</strong>页 A4 PDF</div><div class="fact"><strong>6</strong>张原始界面截图</div><div class="fact"><strong>2</strong>张流程与框架图</div></div></div>
<div class="note"><strong>演示来源</strong><p>使用自编四声部示例，每声部 52 小节，由现有产品代码在 Qt 无显示环境真实运行并截图。未调用在线 AI、未上传谱面。示例打包确认由自动化完成，不代表专业校对认证；真实的末页稀疏提示保留在报告中。</p></div>
<section id="workflow"><div class="section-intro"><h2>01 / 工作流程：讲清用户如何完成任务</h2><p>主流程在本地完成；人工判断、外部修订与可选 AI 分支具有明确边界。</p></div><figure><a href="product_workflow.png" target="_blank"><img src="product_workflow.png" alt="AI 谱务助手工作流程图"></a></figure><div class="links"><a href="product_workflow.png">高清 PNG</a><a href="product_workflow.svg">可编辑 SVG</a></div></section>
<section id="demo"><div class="section-intro"><h2>02 / 运行演示：从输入到打包</h2><p>动画依次展示导入、生成中、结果预览、疑点定位和交付完成五个状态。</p></div><figure><a href="product_demo.gif" target="_blank"><img src="product_demo.gif" alt="真实产品运行截图动画" loading="lazy"></a><figcaption>由真实运行截图编排；动画停留时间经过展示性调整，不作为处理耗时测量。</figcaption></figure></section>
<section><h2>03 / 功能细节：实际分谱与检查入口</h2><p>下图为产品界面下半区的真实截图裁切。原始全窗口截图见后续列表。</p><figure><a href="feature_preview_detail.png" target="_blank"><img src="feature_preview_detail.png" alt="分谱结果和 PDF 预览细节" loading="lazy"></a></figure></section>
<section><h2>04 / 原始截图：可用于面试材料</h2><p>点击打开原图。界面文字与乐谱均来自实际程序渲染。</p><div class="grid">
<figure><a href="01_import_and_rules.png" target="_blank"><img src="01_import_and_rules.png" alt="导入与规则配置" loading="lazy"></a><figcaption>1. 导入总谱：显示四个声部及其小节数，配置输出范围与规则。</figcaption></figure>
<figure><a href="02_generating.png" target="_blank"><img src="02_generating.png" alt="批量生成执行中" loading="lazy"></a><figcaption>2. 真实生成过程：后台线程执行任务，显示当前处理声部。</figcaption></figure>
<figure><a href="03_results_and_preview.png" target="_blank"><img src="03_results_and_preview.png" alt="结果与第一页预览" loading="lazy"></a><figcaption>3. 结果与预览：四份分谱生成完成，查看第一页实际谱面。</figcaption></figure>
<figure><a href="04_quality_review.png" target="_blank"><img src="04_quality_review.png" alt="真实检查疑点与页码定位" loading="lazy"></a><figcaption>4. 疑点检查：点击真实的末页稀疏提示，定位第 2 页。</figcaption></figure>
<figure><a href="05_review_confirmation_dialog.png" target="_blank"><img src="05_review_confirmation_dialog.png" alt="人工审阅确认弹窗" loading="lazy"></a><figcaption>5. 产品原有的人工审阅确认弹窗，明确说明未处理项仍保留。</figcaption></figure>
<figure><a href="06_delivery_created.png" target="_blank"><img src="06_delivery_created.png" alt="交付 ZIP 创建完成" loading="lazy"></a><figcaption>6. 交付完成：实际生成包含 PDF、清单和报告的 ZIP。</figcaption></figure>
</div><div class="links"><a href="demo_overview.png">四步骤截图总览</a><a href="generated_part_first.png">生成分谱首图</a><a href="generated_part_last.png">生成分谱末页</a></div></section>
<section id="architecture"><div class="section-intro"><h2>05 / 系统框架：说明模块与数据边界</h2><p>核心处理与交付在本地；可选在线服务只处理经过授权的单页请求。此图表达源码结构，不代表在线服务已经部署。</p></div><figure><a href="system_architecture.png" target="_blank"><img src="system_architecture.png" alt="本地与可选在线 AI 的系统框架图" loading="lazy"></a></figure><div class="links"><a href="system_architecture.png">高清 PNG</a><a href="system_architecture.svg">可编辑 SVG</a></div></section>
<section id="talk"><h2>06 / 配套讲解，约 60 秒</h2><div class="script"><p>这张流程图展示的是从总谱到分谱交付的完整任务。用户先导入已经包含声部结构的 MusicXML，选择需要的声部和交付规则，系统批量输出分谱并做本地检查。</p><p>这里的真实截图使用自编四声部总谱，生成了四份、共八页 PDF。系统发现末页内容较少，点击疑点就能定位到对应页面。用户仍需要结合原谱判断；确认后，产品将分谱、清单和报告一起打包。</p><p>右下角 AI 是可选的单页检查入口，只有逐次授权才上传页面，本次演示没有使用。产品设计的重点是让生成、检查和交付状态清楚可见，实际节时与质量收益还要由目标用户试点验证。</p></div></section>
<footer>依据当前产品源码与本次演示运行整理。当前不支持 PDF 识谱、自动修谱或多人协作。<br>素材说明：<a href="README.md">README</a> · 运行证据：<a href="capture_evidence.json">capture_evidence.json</a> · 输入：<a href="inputs/rehearsal-study.musicxml">原创示例 MusicXML</a></footer>
</main></body></html>'''


def main():
    (OUT / "面试演示素材.html").write_text(PAGE, encoding="utf-8")
    evidence = json.loads((OUT / "capture_evidence.json").read_text(encoding="utf-8"))
    batch = ROOT / evidence["batch_dir"]
    manifest = json.loads((batch / "manifest.json").read_text(encoding="utf-8"))
    outputs = [part for score in manifest["scores"] for part in score["outputs"]]
    assert len(outputs) == 4
    assert sum(part["pages"] for part in outputs) == 8
    assert evidence["online_ai_called"] is False
    assert manifest["reviewed"] is True
    assert all(len(PdfReader(batch / part["file"]).pages) == part["pages"] for part in outputs)
    with zipfile.ZipFile(batch / "delivery.zip") as z:
        assert z.testzip() is None
        assert len(z.namelist()) == 6
        assert sum(name.endswith(".pdf") for name in z.namelist()) == 4
        assert "manifest.json" in z.namelist() and "report.html" in z.namelist()
    images = []
    for path in sorted(OUT.glob("*.png")):
        with Image.open(path) as im:
            im.verify()
        with Image.open(path) as im:
            images.append({"file": path.name, "size": list(im.size)})
    for name in ("product_workflow.svg", "system_architecture.svg"):
        ET.parse(OUT / name)
    with Image.open(OUT / "product_demo.gif") as im:
        assert im.n_frames == 5
        for frame in range(im.n_frames):
            im.seek(frame)
            im.load()
    expected_assets = [
        "README.md", "面试演示素材.html", "capture_evidence.json", "product_demo.gif",
        "product_workflow.svg", "system_architecture.svg", "inputs/rehearsal-study.musicxml",
    ] + [item["file"] for item in images]
    package = ROOT / "docs" / "AI谱务助手_面试演示素材.zip"
    with zipfile.ZipFile(package,"w",compression=zipfile.ZIP_DEFLATED) as z:
        for name in expected_assets:
            z.write(OUT / name, name)
        for path in sorted(batch.rglob("*")):
            if path.is_file():
                z.write(path, path.relative_to(OUT).as_posix())
    with zipfile.ZipFile(package) as z:
        assert z.testzip() is None
        count=len(z.namelist())
    summary={"verified":True,"pngs":images,"gif_frames":5,"parts":4,"pdf_pages":8,
             "delivery_zip_entries":6,"package":str(package),"package_entries":count}
    (OUT / "verification.json").write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps(summary,ensure_ascii=False))


if __name__ == "__main__":
    main()
