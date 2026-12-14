"""Wait for the already registered P2b worker, then audit and draft its evidence report.
Never launches/restarts model runs. Existing analysis/receipt files are not modified.
"""
import argparse
import ctypes
import json
import subprocess
import sys
import os
from pathlib import Path

from score_parts.agent_tools import write_json,sha


def wait_for_existing_process(pid):
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    kernel.OpenProcess.argtypes=[ctypes.c_ulong,ctypes.c_int,ctypes.c_ulong]
    kernel.OpenProcess.restype=ctypes.c_void_p
    kernel.WaitForSingleObject.argtypes=[ctypes.c_void_p,ctypes.c_ulong]
    kernel.WaitForSingleObject.restype=ctypes.c_ulong
    kernel.CloseHandle.argtypes=[ctypes.c_void_p]
    kernel.GetExitCodeProcess.argtypes=[ctypes.c_void_p,ctypes.POINTER(ctypes.c_ulong)]
    handle=kernel.OpenProcess(0x00100000 | 0x1000,0,pid)
    if handle:
        try:
            while True:
                outcome=kernel.WaitForSingleObject(handle,5000)
                if outcome==0:
                    code=ctypes.c_ulong()
                    # Exit code query also needs PROCESS_QUERY_LIMITED_INFORMATION.
                    if kernel.GetExitCodeProcess(handle,ctypes.byref(code)):
                        return {'pid':pid,'observed_terminal':True,'exit_code':code.value}
                    return {'pid':pid,'observed_terminal':True,'exit_code':None}
                if outcome!=258: raise OSError('Cannot observe registered process')
        finally:
            kernel.CloseHandle(handle)
    error=ctypes.get_last_error()
    if error==87:
        return {'pid':pid,'observed_terminal':True,'exit_code':None,'note':'Process ID absent when attaching; completed matrix still required'}
    raise OSError(error,'Cannot attach registered process; do not infer termination')


def finalize(pid):
    root=Path('output/p2b')
    registration=json.loads((root/'execution-evaluation-registration.json').read_text(encoding='utf-8'))
    monitor=root/'finalizer-process.json'
    write_json(monitor,{'pid':os.getpid(),'original_supervisor_pid':pid,
                        'mode':'Observe existing registered shard processes; no model requests or restarts'})
    observed=[]
    for job in registration['jobs']:
        record=json.loads(Path(job['output']+'.process.json').read_text(encoding='utf-8'))
        state=wait_for_existing_process(record['pid'])
        state['output']=job['output']
        if state['exit_code'] not in (0,None): raise RuntimeError('Existing execution worker failed')
        if not (Path(job['output'])/'summary.json').exists():
            raise ValueError('Worker terminal without completed summary; inspect retained evidence, do not restart')
        observed.append(state)
        write_json(root/'execution-observed-terminal.json',{'observation_only':True,'workers':observed,
            'registration_sha256':sha(root/'execution-evaluation-registration.json')})
    log=root/'final-analysis-console.json'
    with log.open('x',encoding='utf-8') as stream:
        completed=subprocess.run([sys.executable,'tools/analyze_p2b.py','--stage','complete'],stdout=stream,
                                 stderr=subprocess.STDOUT,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    if completed.returncode: raise RuntimeError('Final artifact/contract audit failed; inspect retained log')
    data=json.loads((root/'analysis-complete.json').read_text(encoding='utf-8'))
    table=[]
    for arm in ('workflow','rules','agent-none','agent-progressive','agent-progressive-ack'):
        all_scores=data['execution_all']['arms'][arm]
        feasible=data['execution_feasible']['arms'][arm]
        infeasible=data['execution_infeasible']['arms'][arm]
        table.append(f"| {arm} | {all_scores['pass@1']:.1%} | {feasible['pass@1']:.1%} | {feasible['pass^3']:.1%} | {infeasible['pass@1']:.1%} |")
    route=data['routing_evaluation']['policies']
    ack=data['ack_exposure'];usage=data['usage']
    document=f'''# P2b 困难任务评测验收

本文件由原始产物复验和完整矩阵分析生成，仍需最终逐项审阅。没有修改冻结输入、候选、模型回执或失败轨迹。

## 任务与独立证据

八部未进入 P2-v1 的真实 CC0 作品，各声部 128 小节；四个开发、四个测试作品族。24 个执行任务和 64 个名义路由案例。每个 split 只有八份独特路由提示，重复作品标签不算新的独立意图。

72 组支持范围内布局经过渲染和第二次独立内容/页数读取。执行任务分 already_satisfied、page_reduction、geometric_recovery、bounded_infeasible。测试包含两种满足目标控制、两种页数压缩、四种几何恢复、四种政策内不可满足目标，各三次重复。

冻结数据/运行时哈希：`{data['dataset']['freeze_sha256']}`。Python 和依赖版本进入冻结；模型配置逐适配器匹配；原 P2-v1 数据和源码归档保留。

## 冻结路由对照

D2 描述、技能正文、工具和预算相同，仅增加明确支持范围的上下文。测试各 96 次请求，整组选择正确率 legacy **{route['legacy']['exact']:.2%}**，scope **{route['scope']['exact']:.2%}**；纯不支持请求 legacy **{route['legacy']['unsupported_exact']:.1%}**，scope **{route['scope']['unsupported_exact']:.1%}**。

配对分析按八份独特提示/四个 contrast 组处理。收益区间探索性强，不能推导到未见意图或任意乐队。scope 提示只用于路由实验，没有混入下面的执行臂。

## 完整执行对照

12 任务 × 五臂 × 三次 = 180 次，两个隔离作品分片。每臂均有 36 次运行，其中可行任务 24 次，不可满足目标 12 次。模型、D2、技能内容、初始布局、12 次工具、3 次修改、16,000 累计 tokens 和 21 控制轮限制一致。只有 ack 臂允许每文档一次无正文重载的确认。

| 臂 | 全任务 pass@1 | 可行任务 pass@1 | 可行任务 pass^3 | 政策内不可满足任务正确升级 |
| --- | ---: | ---: | ---: | ---: |
{chr(10).join(table)}

实际触发恢复确认的运行数：**{len(ack)}**。若未触发确认，严格/恢复臂之间的随机差值不能归因于恢复机制。预算停止仅在此前已生成完全符合当前几何/内容检查的候选时保留为成功；不可满足任务必须显式升级并有九状态见证，预算停止不计正确模型判断。

独立合约审计：{data['execution_contract_audit']['runs_audited']} 次，全部通过={data['execution_contract_audit']['all_contracts_pass']}。检查任务、初始布局、加载策略、模型配置、工具/修改/控制次数、token 事件账目、技能正文不重复注入和超预算后不执行工具。交付与升级均重新读取实际 XML、声部元数据、文件哈希和 PDF 页数。

分难度、配对收益/回退、page regret 覆盖和失败原因见 `docs/p2b-evidence/complete-analysis.json`。只有四个测试作品族，所有统计为探索性；不宣称专业演奏验收。

## 用量与边界

已完成请求/回执测得输入 {usage['measured_record_totals']['tokens_in']:,}、输出 {usage['measured_record_totals']['tokens_out']:,}、输入中的缓存读取 {usage['measured_record_totals']['cache_read']:,}；usage 缺失记录 {usage['missing_records']}。按已有官方峰谷费率估算区间见 JSON，不是实际账单；原始 cost_usd 不追写。

源是 128 小节四重奏片段，截断可能留下连线/延长线。独立见证覆盖内容、身份和页数；稀疏末页等几何标签共享产品检查器。没有专业符号碰撞、音乐性翻页或音高解释认证。路由标签没有独立双人复核。开发作品只校准 P1，测试作品只校准 P4，声部/乐器与 split 绑定；同一任务的各臂仍可配对比较，但开发到测试差异不能仅归因为作品泛化。

## 复验与后续

协议：`docs/P2B_PROTOCOL.md`。完整原始证据：`output/p2b/`；汇总：`docs/p2b-evidence/complete-analysis.json`。命令：`python tools/analyze_p2b.py --stage complete`。

后续改动须根据失败分类另立开发实验，不修改本轮冻结标签或补跑失败。先区分预算效率、过早 finish、规则搜索方向和重复加载的实际暴露，再决定是否调整 agent 或技能默认行为。
'''
    destination=Path('docs/P2B_ACCEPTANCE.md')
    if destination.exists(): raise ValueError('Acceptance report already exists; inspect rather than replace')
    destination.write_text(document,encoding='utf-8')
    write_json(root/'final-audit-complete.json',{'analysis_sha256':sha(root/'analysis-complete.json'),
        'acceptance_sha256':sha(destination),'run_contracts':data['execution_contract_audit'],
        'manual_completion_audit_required':True,'observed_workers':observed})
    print('Final artifact/contract audit and draft report complete',flush=True)

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--wait-pid',type=int,required=True)
    finalize(parser.parse_args().wait_pid)
