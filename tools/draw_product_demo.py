"""Draw editable product diagrams and arrange genuine Qt captures for a portfolio."""

from __future__ import annotations

import html
import json
import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "demo-assets"
FONT = "C:/Windows/Fonts/msyh.ttc"
BOLD = "C:/Windows/Fonts/msyhbd.ttc"
BG = "#F4F7FB"
INK = "#18334D"
MUTED = "#536B81"
LINE = "#CBD7E2"
TEAL = "#087F83"
TEAL_LIGHT = "#E9F6F4"
AMBER = "#AE6D15"
AMBER_LIGHT = "#FFF5E3"
WHITE = "#FFFFFF"


class Canvas:
    def __init__(self, width, height):
        self.w, self.h = width, height
        self.im = Image.new("RGB", (width, height), BG)
        self.d = ImageDraw.Draw(self.im)
        self.svg = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
                    f'<rect width="{width}" height="{height}" fill="{BG}"/>']

    def box(self, xy, fill=WHITE, border=LINE, radius=22, width=2):
        x0, y0, x1, y1 = xy
        self.d.rounded_rectangle(xy, radius, fill=fill, outline=border, width=width)
        self.svg.append(f'<rect x="{x0}" y="{y0}" width="{x1-x0}" height="{y1-y0}" rx="{radius}" fill="{fill}" stroke="{border}" stroke-width="{width}"/>')

    def text(self, xy, value, size=30, color=INK, bold=False, max_width=None):
        font = ImageFont.truetype(BOLD if bold else FONT, size)
        if max_width is not None and self.d.textlength(value, font=font) > max_width:
            raise ValueError(f"Text is too wide: {value!r} ({self.d.textlength(value,font=font)} > {max_width})")
        x, y = xy
        self.d.text((x, y), value, font=font, fill=color, anchor="lt")
        self.svg.append(f'<text x="{x}" y="{y+size*0.88}" fill="{color}" font-family="Microsoft YaHei, Noto Sans CJK SC, sans-serif" font-size="{size}" font-weight="{700 if bold else 400}">{html.escape(value)}</text>')

    def lines(self, xy, values, size=29, color=MUTED, gap=43, max_width=None):
        for i, value in enumerate(values):
            self.text((xy[0], xy[1] + gap*i), value, size, color, max_width=max_width)

    def arrow(self, points, color=TEAL, width=5, dashed=False):
        if dashed:
            for start, end in zip(points[:-1], points[1:]):
                dx, dy = end[0]-start[0], end[1]-start[1]
                distance = math.hypot(dx, dy)
                for offset in range(0, int(distance), 22):
                    a, b = offset/distance, min(offset+12,distance)/distance
                    self.d.line([(start[0]+dx*a,start[1]+dy*a),(start[0]+dx*b,start[1]+dy*b)],fill=color,width=width)
        else:
            self.d.line(points, fill=color, width=width, joint="curve")
        x,y=points[-1]
        px,py=points[-2]
        angle=math.atan2(y-py,x-px)
        back=17
        vertices=[(x,y),(x-back*math.cos(angle)+9*math.sin(angle),y-back*math.sin(angle)-9*math.cos(angle)),
                  (x-back*math.cos(angle)-9*math.sin(angle),y-back*math.sin(angle)+9*math.cos(angle))]
        self.d.polygon(vertices,fill=color)
        coords=" ".join(f"{a},{b}" for a,b in points)
        dash=' stroke-dasharray="12 10"' if dashed else ''
        self.svg.append(f'<polyline points="{coords}" fill="none" stroke="{color}" stroke-width="{width}" stroke-linejoin="round"{dash}/>')
        self.svg.append(f'<polygon points="{" ".join(f"{a},{b}" for a,b in vertices)}" fill="{color}"/>')

    def title(self, title, subtitle, tag):
        self.text((78,64),title,58,bold=True)
        self.text((80,151),subtitle,28,MUTED,max_width=2000)
        self.box((2020,66,2320,123),fill=TEAL_LIGHT,border=TEAL_LIGHT,radius=28)
        self.text((2048,80),tag,25,TEAL,bold=True,max_width=250)

    def node(self, xy, number, title, details, accent=TEAL, tint=WHITE):
        self.box(xy,fill=tint)
        x,y,x1,y1=xy
        self.text((x+28,y+24),number,25,accent,bold=True)
        self.text((x+28,y+67),title,36,INK,bold=True,max_width=x1-x-56)
        self.lines((x+28,y+122),details,size=28,gap=40,max_width=x1-x-56)

    def save(self, name):
        OUT.mkdir(parents=True,exist_ok=True)
        self.im.save(OUT/f"{name}.png")
        (OUT/f"{name}.svg").write_text("\n".join(self.svg+["</svg>"]),encoding="utf-8")


def workflow():
    c=Canvas(2400,1510)
    c.title("AI 谱务助手 · 工作流程", "从结构化总谱到分谱交付：生成、检查、审阅和打包在同一流程中完成", "产品工作流程")
    c.text((80,239),"本地生成与检查",30,TEAL,bold=True)
    c.node((80,300,600,510),"01","导入总谱",["MXL / MusicXML / XML","仅支持 partwise 格式"])
    c.node((650,300,1170,510),"02","确定输出规则",["选择声部、命名和谱面比例","保存或复用交付预设"])
    c.node((1220,300,1740,510),"03","批量生成分谱",["按声部提取并重新排版","独立批次目录 · A4 PDF"])
    c.node((1790,300,2320,510),"04","执行本地检查",["数量、PDF、尺寸与可见疑点","失败按总谱记录并继续批次"])
    for x in (600,1170,1740): c.arrow([(x,405),(x+50,405)])
    c.text((80,555),"提取时校验小节内容指纹；PDF 另做可读性与版面检查。两者均不能替代专业校对。",28,MUTED,max_width=2220)
    c.text((80,642),"人工判断与交付",30,TEAL,bold=True)
    c.node((1760,710,2320,920),"05","人工审阅与判断",["预览页面、定位疑点、对照原谱","程序提示与 AI 建议分开标记"],tint=TEAL_LIGHT)
    c.node((1130,710,1640,920),"06","确认后打包",["弹出人工审阅确认","未处理疑点仍保留在报告"])
    c.node((80,710,1010,920),"07","形成交付包",["分谱 PDF  +  manifest.json  +  report.html","生成 delivery.zip；不包含原始总谱"])
    c.arrow([(2055,510),(2055,710)])
    c.arrow([(1760,815),(1640,815)])
    c.arrow([(1130,815),(1010,815)])
    c.box((80,1110,1010,1360),fill=WHITE)
    c.text((110,1141),"适用范围与边界",34,bold=True)
    c.lines((110,1200),["当前不支持 PDF 识谱、音频或 MIDI 转谱。","“已处理”是审阅标记，不会自动修改谱面。","点击确认不代表问题已全部修复或通过专业验收。"],28,gap=44,max_width=870)
    c.node((1130,1110,1640,1360),"需要修订时","回到外部编辑器",["修改源谱后重新导入、生成","精细修谱不在当前产品内"],accent=MUTED)
    c.arrow([(1810,920),(1810,1000),(1385,1000),(1385,1110)],color=MUTED,dashed=True)
    c.node((1760,1110,2320,1360),"可选分支","逐页授权 AI 检查",["只上传当前页 PNG 与少量元数据","返回版面建议；不自动改谱","本次截图演示未调用在线 AI"],accent=AMBER,tint=AMBER_LIGHT)
    c.arrow([(2230,920),(2230,1110)],color=AMBER,dashed=True)
    c.arrow([(1915,1110),(1915,920)],color=AMBER,dashed=True)
    c.text((2248,985),"授权",23,AMBER)
    c.text((1810,1038),"建议返回",23,AMBER)
    c.text((80,1436),"依据：desktop.py · engine.py · quality.py · batch.py · ai_client.py。图示当前实现；非产品界面截图。",24,MUTED,max_width=2240)
    c.save("product_workflow")


def architecture():
    c=Canvas(2400,1530)
    c.title("AI 谱务助手 · 系统框架", "本地完成核心交付，在线 AI 通过独立服务提供可选的单页版面建议", "系统与数据边界")
    c.box((70,230,1560,1390),fill="#EBF4F8",border="#BCD1DE",radius=30)
    c.box((1640,230,2330,1390),fill=AMBER_LIGHT,border="#E7CD9F",radius=30)
    c.text((110,263),"用户本地 · 无需账户或网络即可生成与检查",30,TEAL,bold=True,max_width=1410)
    c.text((1680,263),"在线可选 · 需独立部署",30,AMBER,bold=True,max_width=610)
    c.node((130,330,1500,520),"交互层 · desktop.py","Windows 桌面界面 / PySide6",["文件与文件夹导入 · 声部选择 · 预设 · 页面预览 · 疑点定位 · 人工确认"],tint=WHITE)
    c.box((1000,555,1500,650),fill=WHITE)
    c.text((1025,571),"AI 客户端 · ai_client.py",28,AMBER,bold=True,max_width=450)
    c.text((1025,611),"逐页授权 · 令牌本次使用",25,MUTED,max_width=450)
    c.arrow([(1250,520),(1250,555)],color=AMBER)
    c.node((130,720,760,985),"核心引擎 · engine.py","确定性提取与排版",["解析 partwise MusicXML","提取声部 + 内容指纹比较","Verovio → SVG → A4 PDF"])
    c.node((850,720,1500,985),"本地质检 · quality.py","检查结果与页面渲染",["PDF 可读性、尺寸、页数与标题","空白页、边缘内容、末页稀疏","PDFium 渲染预览；几何规则提示"])
    c.arrow([(440,520),(440,720)])
    c.arrow([(900,520),(900,680),(1175,680),(1175,720)])
    c.arrow([(760,851),(850,851)])
    c.node((130,1110,1500,1320),"批次与交付 · batch.py","本地清单、报告与交付文件",["独立批次目录 · 逐总谱状态与错误 · PDF · manifest.json · report.html","人工确认后生成 delivery.zip；失败与未处理疑点仍可保留在报告"])
    c.arrow([(445,985),(445,1110)])
    c.arrow([(1175,985),(1175,1110)])
    c.node((1700,490,2270,835),"试用服务 · ai_service.py","请求校验与模型调用",["HTTPS + 邀请令牌","按页额度；调用失败退还额度","模型凭证只放在服务端","代码不写入页面图片文件"],accent=AMBER)
    c.arrow([(1500,587),(1700,587)],color=AMBER)
    c.arrow([(1700,625),(1500,625)],color=AMBER,dashed=True)
    c.text((1688,354),"发送：当前页 PNG、曲名、声部、页码",25,AMBER,max_width=620)
    c.text((1688,398),"返回：版面疑点、证据与建议等级",25,AMBER,max_width=620)
    c.node((1700,1110,2270,1320),"外部服务商","视觉模型",["仅提供版面疑点，不修改文件","数据处理政策依服务商及部署"],accent=AMBER)
    c.arrow([(2210,835),(2210,1110)],color=AMBER)
    c.arrow([(2250,1110),(2250,835)],color=AMBER,dashed=True)
    c.text((1725,943),"AI 不接收整份 MXL 或完整 PDF",25,AMBER,max_width=520)
    c.text((1725,990),"本次演示没有发起在线模型请求",25,AMBER,max_width=520)
    c.text((80,1450),"程序检查、模型建议与人工审阅各有边界。当前框架没有多人协作、自动修谱或出版级质量认证。",25,MUTED,max_width=2230)
    c.save("system_architecture")


def screenshot_overview():
    width,height=2400,2100
    im=Image.new("RGB",(width,height),BG)
    d=ImageDraw.Draw(im)
    def t(x,y,v,size=30,bold=False,color=INK):
        d.text((x,y),v,font=ImageFont.truetype(BOLD if bold else FONT,size),fill=color,anchor="lt")
    t(72,60,"AI 谱务助手 · 真实运行截图",56,True)
    t(74,145,"自编四声部示例 · 实际运行现有产品代码 · 4 份分谱 / 共 8 页 · 未调用在线 AI",28,color=MUTED)
    cards=[
        ("01_import_and_rules.png","01  导入总谱与配置规则","识别 4 个声部；选择输出范围、命名和谱面比例。"),
        ("03_results_and_preview.png","02  批量输出与页面预览","已生成 4 份分谱；选择声部查看实际 PDF。"),
        ("04_quality_review.png","03  查看真实检查疑点","本地规则提示末页稀疏，选中疑点定位第 2 页。"),
        ("06_delivery_created.png","04  确认并创建交付包","实际生成 ZIP；演示确认不代表专业校对认证。"),
    ]
    for i,(name,title,subtitle) in enumerate(cards):
        x=70+(i%2)*1165
        y=240+(i//2)*900
        d.rounded_rectangle((x,y,x+1095,y+855),radius=22,fill=WHITE,outline=LINE,width=2)
        t(x+24,y+24,title,34,True)
        t(x+24,y+80,subtitle,25,color=MUTED)
        shot=Image.open(OUT/name).convert("RGB")
        shot.thumbnail((1047,715),Image.Resampling.LANCZOS)
        px=x+(1095-shot.width)//2
        im.paste(shot,(px,y+131))
        d.rectangle((px-1,y+130,px+shot.width,y+131+shot.height),outline=LINE,width=1)
    t(74,2040,"截图来自 Qt 无显示环境中的真实控件渲染；外围标题为作品集说明，未改写产品界面内容。",25,color=MUTED)
    im.save(OUT/"demo_overview.png")


def feature_detail():
    im=Image.new("RGB",(1760,1010),BG)
    d=ImageDraw.Draw(im)
    d.text((60,38),"功能演示 · 分谱结果与真实页面预览",font=ImageFont.truetype(BOLD,43),fill=INK,anchor="lt")
    d.text((62,106),"实际运行：4 个声部 × 52 小节 → 4 份 PDF / 共 8 页；本图截取产品下半区。",font=ImageFont.truetype(FONT,26),fill=MUTED,anchor="lt")
    shot=Image.open(OUT/"03_results_and_preview.png").convert("RGB").crop((0,400,1640,1180))
    im.paste(shot,(60,175))
    d.rectangle((59,174,1700,955),outline=LINE,width=2)
    d.text((62,975),"原创演示谱例 · 在线 AI 未调用 · 首图与完整运行截图均随附",font=ImageFont.truetype(FONT,21),fill=MUTED,anchor="lt")
    im.save(OUT/"feature_preview_detail.png")


def animated_demo():
    stages=[
        ("01_import_and_rules.png","01 / 导入总谱与配置交付规则",3000),
        ("02_generating.png","02 / 执行批量生成",1800),
        ("03_results_and_preview.png","03 / 生成结果与真实 PDF 预览",3000),
        ("04_quality_review.png","04 / 疑点定位与人工复核",3500),
        ("06_delivery_created.png","05 / 确认并创建交付包",3500),
    ]
    frames=[]
    durations=[]
    for name,label,duration in stages:
        frame=Image.new("RGB",(1230,965),BG)
        d=ImageDraw.Draw(frame)
        d.text((24,19),"AI 谱务助手  |  "+label,font=ImageFont.truetype(BOLD,27),fill=INK,anchor="lt")
        source=Image.open(OUT/name).convert("RGB")
        source.thumbnail((1230,885),Image.Resampling.LANCZOS)
        frame.paste(source,((1230-source.width)//2,63))
        d.text((24,927),"真实运行截图 · 原创演示谱例 · 未调用在线 AI",font=ImageFont.truetype(FONT,20),fill=MUTED,anchor="lt")
        frames.append(frame.quantize(colors=224,method=Image.Quantize.MEDIANCUT))
        durations.append(duration)
    frames[0].save(OUT/"product_demo.gif",save_all=True,append_images=frames[1:],duration=durations,loop=0,disposal=2,optimize=False)


if __name__=="__main__":
    workflow()
    architecture()
    screenshot_overview()
    feature_detail()
    animated_demo()
    print(json.dumps({"created":["product_workflow.png","product_workflow.svg","system_architecture.png","system_architecture.svg","demo_overview.png","product_demo.gif"]}))
