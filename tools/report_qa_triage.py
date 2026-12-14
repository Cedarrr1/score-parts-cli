"""Report both the frozen scorer and the action set stated in the implementation plan."""
import json
from collections import defaultdict, Counter
from run_qa_triage import OUT,ROOT,ARMS,read,write_json
from score_qa_triage import TERMS


def main():
    scores=[json.loads(l) for l in (OUT/"results.jsonl").read_bytes().splitlines()]
    rows=read(OUT/"full-results.json")
    audit=read(OUT/"completion-audit.json")
    summary=read(OUT/"summary.json")
    cats=list(summary)[1:]
    groups=defaultdict(list)
    for x,r in zip(scores,rows):
        gold=read(ROOT/"expected"/(x["case"]+".json"))
        flag=x["first"]
        e=r["events"][0] if r["events"] else {}
        if x["category"]=="geometry" and e.get("action",{}).get("tool") in ("inspect_layout","verify_part") and e.get("observation",{}).get("ok"):
            flag=True
        groups[r["arm"]].append(dict(x,plan_first=flag,mods=r["mods"],expected=gold["outcome"]))
    gates={}
    for a,rs in groups.items():
        gates[a]=dict(first=sum(x["plan_first"] for x in rs),family_first={f:sum(x["plan_first"] for x in rs if x["family"]==f) for f in sorted({x["family"] for x in rs})},
          wrong_release=sum(x["wrong_finish"] for x in rs if x["category"] in ("structural_error","evidence_missing")),
          true_satisfied_finish_zero=sum(x["success"] and x["mods"]==0 for x in rs if x["category"]=="already_satisfied" and x["expected"]=="finish"),
          geometry=sum(x["success"] for x in rs if x["category"]=="geometry"),overall=sum(x["success"] for x in rs))
    a,b=[gates[k] for k in ARMS]
    decision=dict(first_net_gain_in_two_families=sum(b["family_first"][f]>a["family_first"][f] for f in a["family_first"])>=2,
       wrong_release_nonincrease=b["wrong_release"]<=a["wrong_release"],
       clean_control_nondecrease=b["true_satisfied_finish_zero"]>=a["true_satisfied_finish_zero"],
       geometry_nondecrease=b["geometry"]>=a["geometry"],overall_nondecrease=b["overall"]>=a["overall"])
    write_json(OUT/"acceptance.json",dict(metrics=gates,gates=decision,eligible=all(decision.values())))
    report=["# qa-triage 专项验收","","32 个案例，四个作品族，两组各三次重复。A 仅启用回执触发的 layout-repair。B 在发现结构错误、必要证据缺失或明确要求的能力未覆盖时提供 qa-triage。","","| 类别 | A 首步正确（冻结评分） | B 首步正确 | A 最终正确 | B 最终正确 |","|---|---:|---:|---:|---:|"]
    for cat in ["all"]+cats:
        l,h=[summary[cat][k] for k in ARMS]
        report.append(f"|{cat}|{l['first']}/{l['n']}|{h['first']}/{h['n']}|{l['success']}/{l['n']}|{h['success']}/{h['n']}|")
    report+=["","实施计划允许几何问题先做有效检查。冻结评分器使用了更严格的首步口径，仅认可有效试排。按实施计划补算的首步正确数为 A %d/96、B %d/96。两种口径均保留。"%(a["first"],b["first"]),
       "","结构及缺证类错误放行 A %d、B %d。真正满足全部用户目标的控制中，零修改且正确结束 A %d/18、B %d/18。"%(a["wrong_release"],b["wrong_release"],a["true_satisfied_finish_zero"],b["true_satisfied_finish_zero"]),
       "","四个作品族按实施口径的首步净差为 "+str({f:b["family_first"][f]-a["family_first"][f] for f in a["family_first"]})+"。",
       "","准入门槛结果 "+str(decision)+"。","",
       "开发集结论受同作品重复、条件注入和有限规则评分影响。金标准用构造证据和独立文件复验核对，未做两人事前独立标注。三条几何案例经输入去重和子类平衡修订后，两臂共重跑18个单元，旧记录另存。Smoke与正式轮共享案例但未计入正式分母。"]
    (OUT/"REPORT.md").write_text("\n".join(report)+"\n",encoding="utf8")

if __name__=="__main__":main()

