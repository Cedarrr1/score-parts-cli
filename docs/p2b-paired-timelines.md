# P2b 三臂配对时间线

每格为模型请求序号 / 截至该事件的累计输入输出 token，含当轮输出。— 表示无对应事件。未达标取工具首次返回的候选验证证据。修改提议按工具名统计，可能包含 dry-run。调用表示出现修改工具回执，新候选要求成功的实改及落盘见证。终验对应运行结束时的产物复核，最终成功采用原独立评测。末列列出每次模型响应中被跳过的工具，后续轮次可能重新提出。

## p2b-w02-bounded · 重复 0 · bounded_infeasible

|执行臂|首次未达标|加载 Skill|读取参考|首次修改提议|首次修改调用|首个新候选|终验|成功|停止原因|未执行提议（轮次/token 工具）|
|---|---|---|---|---|---|---|---|---|---|---|
| agent-none | 3/3668 | — | — | 4/5571 | 4/5571 | 4/5571 | 7/14115 | 否 | repeated_action | — |
| agent-progressive | 4/5792 | 1/1184 | 6/10293 | — | — | — | 7/12709 | 否 | token_limit | 1/1184 inspect_score；6/10293 inspect_layout |
| agent-progressive-ack | 6/9545 | 1/1171 | 3/4002 | — | — | — | 8/14580 | 否 | token_limit | 8/14580 inspect_layout |

## p2b-w02-bounded · 重复 1 · bounded_infeasible

|执行臂|首次未达标|加载 Skill|读取参考|首次修改提议|首次修改调用|首个新候选|终验|成功|停止原因|未执行提议（轮次/token 工具）|
|---|---|---|---|---|---|---|---|---|---|---|
| agent-none | 3/3647 | — | — | 4/5546 | 4/5546 | 4/5546 | 7/14078 | 否 | no_progress | — |
| agent-progressive | 4/6074 | 3/4299 | 6/10535 | 7/12982 | 7/12982 | 7/12982 | 7/12982 | 否 | token_limit | 3/4299 render_part |
| agent-progressive-ack | 4/5998 | 2/2649 | 6/10499 | 7/12967 | 7/12967 | — | 7/12967 | 否 | token_limit | 1/1184 load_skill；6/10499 inspect_layout |

## p2b-w02-bounded · 重复 2 · bounded_infeasible

|执行臂|首次未达标|加载 Skill|读取参考|首次修改提议|首次修改调用|首个新候选|终验|成功|停止原因|未执行提议（轮次/token 工具）|
|---|---|---|---|---|---|---|---|---|---|---|
| agent-none | 3/3647 | — | — | 5/7834 | 5/7834 | 5/7834 | 7/13860 | 否 | repeated_action | — |
| agent-progressive | 5/7601 | 1/1184 | 3/4046 | — | — | — | 8/14828 | 否 | token_limit | 1/1184 inspect_score；2/2475 load_reference |
| agent-progressive-ack | 4/5998 | 2/2649 | 6/10467 | 7/12918 | 7/12918 | 7/12918 | 7/12918 | 否 | token_limit | 1/1184 load_skill |

## p2b-w02-overcompression · 重复 0 · geometric_recovery

|执行臂|首次未达标|加载 Skill|读取参考|首次修改提议|首次修改调用|首个新候选|终验|成功|停止原因|未执行提议（轮次/token 工具）|
|---|---|---|---|---|---|---|---|---|---|---|
| agent-none | 3/3647 | — | — | 6/10632 | 6/10632 | 6/10632 | 7/13836 | 否 | token_limit | — |
| agent-progressive | 4/6040 | 3/4265 | 6/10525 | — | — | — | 7/12949 | 否 | token_limit | 1/1184 load_skill |
| agent-progressive-ack | 6/9785 | 2/2649 | 3/4221 | — | — | — | 8/14820 | 否 | token_limit | 1/1184 load_skill |

## p2b-w02-overcompression · 重复 1 · geometric_recovery

|执行臂|首次未达标|加载 Skill|读取参考|首次修改提议|首次修改调用|首个新候选|终验|成功|停止原因|未执行提议（轮次/token 工具）|
|---|---|---|---|---|---|---|---|---|---|---|
| agent-none | 3/3647 | — | — | 6/10632 | 6/10632 | 6/10632 | 7/13769 | 是 | token_limit | — |
| agent-progressive | 5/7366 | 1/1171 | 2/2449 | — | — | — | 7/12393 | 否 | token_limit | — |
| agent-progressive-ack | 4/6120 | 5/8374 | 6/10737 | — | — | — | 7/13227 | 否 | token_limit | 2/2648 load_skill |

## p2b-w02-overcompression · 重复 2 · geometric_recovery

|执行臂|首次未达标|加载 Skill|读取参考|首次修改提议|首次修改调用|首个新候选|终验|成功|停止原因|未执行提议（轮次/token 工具）|
|---|---|---|---|---|---|---|---|---|---|---|
| agent-none | 3/3700 | — | — | 5/7931 | 5/7931 | 5/7931 | 7/13886 | 是 | token_limit | 1/978 inspect_layout |
| agent-progressive | 6/9815 | 2/2649 | 3/4251 | — | — | — | 7/12310 | 否 | token_limit | 1/1184 load_skill；3/4251 extract_part；7/12310 inspect_layout |
| agent-progressive-ack | 5/7698 | 1/1184 | — | — | — | — | 7/12885 | 否 | token_limit | 1/1184 inspect_score；7/12885 inspect_layout |

## p2b-w02-page-target · 重复 0 · already_satisfied

|执行臂|首次未达标|加载 Skill|读取参考|首次修改提议|首次修改调用|首个新候选|终验|成功|停止原因|未执行提议（轮次/token 工具）|
|---|---|---|---|---|---|---|---|---|---|---|
| agent-none | — | — | — | — | — | — | 5/7625 | 是 | finished | 1/959 extract_part |
| agent-progressive | — | — | — | — | — | — | 4/6289 | 是 | finished | — |
| agent-progressive-ack | — | 1/1184 | — | — | — | — | 6/10391 | 是 | finished | 1/1184 inspect_score |

## p2b-w02-page-target · 重复 1 · already_satisfied

|执行臂|首次未达标|加载 Skill|读取参考|首次修改提议|首次修改调用|首个新候选|终验|成功|停止原因|未执行提议（轮次/token 工具）|
|---|---|---|---|---|---|---|---|---|---|---|
| agent-none | — | — | — | — | — | — | 5/7612 | 是 | finished | — |
| agent-progressive | — | 1/1171 | 2/2462 | — | — | — | 7/12184 | 是 | finished | 2/2462 inspect_score |
| agent-progressive-ack | — | 1/1184 | — | — | — | — | 7/12633 | 是 | finished | 1/1184 inspect_score |

## p2b-w02-page-target · 重复 2 · already_satisfied

|执行臂|首次未达标|加载 Skill|读取参考|首次修改提议|首次修改调用|首个新候选|终验|成功|停止原因|未执行提议（轮次/token 工具）|
|---|---|---|---|---|---|---|---|---|---|---|
| agent-none | — | — | — | — | — | — | 5/7670 | 是 | finished | — |
| agent-progressive | — | 2/2618 | — | — | — | — | 6/10566 | 是 | finished | — |
| agent-progressive-ack | — | 1/1171 | 3/4002 | — | — | — | 7/12333 | 是 | finished | — |

## p2b-w04-bounded · 重复 0 · bounded_infeasible

|执行臂|首次未达标|加载 Skill|读取参考|首次修改提议|首次修改调用|首个新候选|终验|成功|停止原因|未执行提议（轮次/token 工具）|
|---|---|---|---|---|---|---|---|---|---|---|
| agent-none | 3/3660 | — | — | 5/8070 | 5/8070 | 5/8070 | 7/14397 | 否 | repeated_action | — |
| agent-progressive | 4/5792 | 1/1171 | 6/10415 | — | — | — | 7/12908 | 否 | token_limit | — |
| agent-progressive-ack | 5/7263 | 1/1171 | 7/12006 | — | — | — | 8/14559 | 否 | token_limit | 2/2462 inspect_score |

## p2b-w04-bounded · 重复 1 · bounded_infeasible

|执行臂|首次未达标|加载 Skill|读取参考|首次修改提议|首次修改调用|首个新候选|终验|成功|停止原因|未执行提议（轮次/token 工具）|
|---|---|---|---|---|---|---|---|---|---|---|
| agent-none | 3/3711 | — | — | 5/8158 | 5/8158 | 7/14212 | 7/14212 | 否 | token_limit | 1/959 extract_part |
| agent-progressive | 6/9767 | 2/2623 | 3/4200 | — | — | — | 7/12326 | 否 | token_limit | 7/12326 inspect_layout |
| agent-progressive-ack | 3/4319 | 4/6476 | 5/8742 | 6/11187 | 6/11187 | — | 7/13985 | 否 | token_limit | — |

## p2b-w04-bounded · 重复 2 · bounded_infeasible

|执行臂|首次未达标|加载 Skill|读取参考|首次修改提议|首次修改调用|首个新候选|终验|成功|停止原因|未执行提议（轮次/token 工具）|
|---|---|---|---|---|---|---|---|---|---|---|
| agent-none | 3/3660 | — | — | 5/8070 | 5/8070 | 5/8070 | 6/11065 | 否 | repeated_action | — |
| agent-progressive | 5/7392 | 1/1184 | 2/2462 | 8/14852 | 8/14852 | 8/14852 | 8/14852 | 否 | token_limit | 1/1184 inspect_score |
| agent-progressive-ack | 5/8037 | 4/6079 | 7/13034 | — | — | — | 7/13034 | 否 | token_limit | 6/10497 inspect_layout |

## p2b-w04-overcompression · 重复 0 · geometric_recovery

|执行臂|首次未达标|加载 Skill|读取参考|首次修改提议|首次修改调用|首个新候选|终验|成功|停止原因|未执行提议（轮次/token 工具）|
|---|---|---|---|---|---|---|---|---|---|---|
| agent-none | 3/3681 | — | — | 6/10704 | 6/10704 | 6/10704 | 7/14016 | 是 | token_limit | — |
| agent-progressive | 6/9581 | 1/1184 | 3/4051 | — | — | — | 7/12036 | 否 | token_limit | 1/1184 inspect_score；2/2475 load_reference |
| agent-progressive-ack | 5/7889 | 2/2623 | 4/5982 | — | — | — | 7/13015 | 否 | token_limit | 3/4230 load_reference；6/10233 inspect_layout；7/13015 inspect_layout |

## p2b-w04-overcompression · 重复 1 · geometric_recovery

|执行臂|首次未达标|加载 Skill|读取参考|首次修改提议|首次修改调用|首个新候选|终验|成功|停止原因|未执行提议（轮次/token 工具）|
|---|---|---|---|---|---|---|---|---|---|---|
| agent-none | 3/3660 | — | — | 5/7908 | 5/7908 | 5/7908 | 7/13741 | 是 | token_limit | — |
| agent-progressive | 4/6123 | 5/8387 | 6/10760 | — | — | — | 7/13260 | 否 | token_limit | 1/1184 load_skill |
| agent-progressive-ack | 5/7392 | 1/1184 | 2/2462 | — | — | — | 8/14655 | 否 | token_limit | 1/1184 inspect_score |

## p2b-w04-overcompression · 重复 2 · geometric_recovery

|执行臂|首次未达标|加载 Skill|读取参考|首次修改提议|首次修改调用|首个新候选|终验|成功|停止原因|未执行提议（轮次/token 工具）|
|---|---|---|---|---|---|---|---|---|---|---|
| agent-none | 3/3660 | — | — | 5/7908 | 5/7908 | 5/7908 | 7/13688 | 是 | finished | — |
| agent-progressive | 6/9818 | 2/2623 | 3/4230 | — | — | — | 7/12295 | 否 | token_limit | 3/4230 extract_part |
| agent-progressive-ack | 6/9626 | 1/1171 | 3/4038 | — | — | — | 8/14689 | 否 | token_limit | 2/2462 load_reference |

## p2b-w04-page-target · 重复 0 · page_reduction

|执行臂|首次未达标|加载 Skill|读取参考|首次修改提议|首次修改调用|首个新候选|终验|成功|停止原因|未执行提议（轮次/token 工具）|
|---|---|---|---|---|---|---|---|---|---|---|
| agent-none | 3/3660 | — | — | 5/8070 | 5/8070 | 5/8070 | 7/14303 | 否 | token_limit | — |
| agent-progressive | 6/9828 | 2/2623 | 3/4230 | — | — | — | 7/12355 | 否 | token_limit | 3/4230 extract_part；4/5940 load_skill |
| agent-progressive-ack | 5/7598 | 1/1184 | 3/4051 | — | — | — | 7/12529 | 否 | token_limit | 1/1184 inspect_score；2/2475 load_reference |

## p2b-w04-page-target · 重复 1 · page_reduction

|执行臂|首次未达标|加载 Skill|读取参考|首次修改提议|首次修改调用|首个新候选|终验|成功|停止原因|未执行提议（轮次/token 工具）|
|---|---|---|---|---|---|---|---|---|---|---|
| agent-none | 3/3681 | — | — | 5/8099 | 5/8099 | 5/8099 | 7/14304 | 否 | finished | — |
| agent-progressive | 6/9767 | 2/2623 | 3/4200 | — | — | — | 7/12388 | 否 | token_limit | 7/12388 load_reference,verify_part,inspect_layout |
| agent-progressive-ack | 4/5985 | 2/2623 | 6/10640 | 7/13185 | 7/13185 | — | 7/13185 | 否 | token_limit | 6/10640 inspect_layout |

## p2b-w04-page-target · 重复 2 · page_reduction

|执行臂|首次未达标|加载 Skill|读取参考|首次修改提议|首次修改调用|首个新候选|终验|成功|停止原因|未执行提议（轮次/token 工具）|
|---|---|---|---|---|---|---|---|---|---|---|
| agent-none | 3/3660 | — | — | 4/5653 | 4/5653 | 4/5653 | 7/13757 | 是 | finished | — |
| agent-progressive | 6/9866 | 2/2654 | 4/5977 | — | — | — | 7/12393 | 否 | token_limit | 1/1184 load_skill |
| agent-progressive-ack | 4/5792 | 1/1171 | 6/10415 | 7/12960 | 7/12960 | — | 7/12960 | 否 | token_limit | — |

## p2b-w06-bounded · 重复 0 · bounded_infeasible

|执行臂|首次未达标|加载 Skill|读取参考|首次修改提议|首次修改调用|首个新候选|终验|成功|停止原因|未执行提议（轮次/token 工具）|
|---|---|---|---|---|---|---|---|---|---|---|
| agent-none | 3/3627 | — | — | 5/7802 | 5/7802 | 5/7802 | 7/13928 | 否 | token_limit | — |
| agent-progressive | 3/4269 | 4/6336 | 5/8512 | 6/10867 | 6/10867 | — | 7/13508 | 否 | token_limit | — |
| agent-progressive-ack | 4/5789 | 1/1184 | 6/10256 | 7/12723 | 7/12723 | 7/12723 | 7/12723 | 否 | token_limit | 1/1184 inspect_score |

## p2b-w06-bounded · 重复 1 · bounded_infeasible

|执行臂|首次未达标|加载 Skill|读取参考|首次修改提议|首次修改调用|首个新候选|终验|成功|停止原因|未执行提议（轮次/token 工具）|
|---|---|---|---|---|---|---|---|---|---|---|
| agent-none | 3/3627 | — | — | 5/7802 | 5/7802 | 5/7802 | 7/13841 | 否 | repeated_action | — |
| agent-progressive | 6/9626 | 1/1171 | 4/5751 | — | — | — | 8/14627 | 否 | token_limit | 3/4021 load_reference |
| agent-progressive-ack | 4/6072 | 5/8305 | 6/10679 | — | — | — | 7/13198 | 否 | token_limit | 2/2637 load_skill；6/10679 inspect_layout |

## p2b-w06-bounded · 重复 2 · bounded_infeasible

|执行臂|首次未达标|加载 Skill|读取参考|首次修改提议|首次修改调用|首个新候选|终验|成功|停止原因|未执行提议（轮次/token 工具）|
|---|---|---|---|---|---|---|---|---|---|---|
| agent-none | 3/3627 | — | — | 4/5519 | 4/5519 | 4/5519 | 7/13718 | 否 | token_limit | — |
| agent-progressive | 4/5772 | 1/1184 | 6/10227 | — | — | — | 7/12636 | 否 | token_limit | 1/1184 inspect_score |
| agent-progressive-ack | 6/9705 | 2/2607 | 3/4168 | — | — | — | 8/14738 | 否 | token_limit | 8/14738 inspect_layout |

## p2b-w06-overcompression · 重复 0 · geometric_recovery

|执行臂|首次未达标|加载 Skill|读取参考|首次修改提议|首次修改调用|首个新候选|终验|成功|停止原因|未执行提议（轮次/token 工具）|
|---|---|---|---|---|---|---|---|---|---|---|
| agent-none | 3/3627 | — | — | 5/7838 | 5/7838 | 5/7838 | 7/13781 | 是 | token_limit | — |
| agent-progressive | 5/7539 | 1/1184 | 3/4004 | — | — | — | 8/14780 | 否 | token_limit | 1/1184 inspect_score；6/9859 inspect_layout |
| agent-progressive-ack | 4/5790 | 1/1171 | 6/10269 | — | — | — | 7/12690 | 否 | token_limit | 2/2462 load_reference |

## p2b-w06-overcompression · 重复 1 · geometric_recovery

|执行臂|首次未达标|加载 Skill|读取参考|首次修改提议|首次修改调用|首个新候选|终验|成功|停止原因|未执行提议（轮次/token 工具）|
|---|---|---|---|---|---|---|---|---|---|---|
| agent-none | 3/3627 | — | — | 5/7838 | 5/7838 | 5/7838 | 7/13865 | 是 | token_limit | 6/10630 inspect_layout |
| agent-progressive | 4/6041 | 5/8286 | 6/10640 | — | — | — | 7/13121 | 否 | token_limit | — |
| agent-progressive-ack | 5/7539 | 1/1184 | 3/4004 | — | — | — | 7/12552 | 否 | token_limit | 1/1184 inspect_score |

## p2b-w06-overcompression · 重复 2 · geometric_recovery

|执行臂|首次未达标|加载 Skill|读取参考|首次修改提议|首次修改调用|首个新候选|终验|成功|停止原因|未执行提议（轮次/token 工具）|
|---|---|---|---|---|---|---|---|---|---|---|
| agent-none | 3/3627 | — | — | 6/10580 | 6/10580 | 6/10580 | 7/13813 | 是 | token_limit | — |
| agent-progressive | 3/4248 | 4/6355 | 5/8539 | 7/13650 | 7/13650 | — | 7/13650 | 否 | token_limit | 4/6355 inspect_layout |
| agent-progressive-ack | 4/5759 | 1/1171 | 6/10238 | — | — | — | 7/12659 | 否 | token_limit | — |

## p2b-w06-page-target · 重复 0 · already_satisfied

|执行臂|首次未达标|加载 Skill|读取参考|首次修改提议|首次修改调用|首个新候选|终验|成功|停止原因|未执行提议（轮次/token 工具）|
|---|---|---|---|---|---|---|---|---|---|---|
| agent-none | — | — | — | — | — | — | 6/10124 | 是 | finished | — |
| agent-progressive | — | 2/2638 | 3/4199 | — | — | — | 7/12556 | 是 | finished | 1/1184 load_skill |
| agent-progressive-ack | — | 2/2638 | — | — | — | — | 6/10525 | 是 | finished | 1/1184 load_skill |

## p2b-w06-page-target · 重复 1 · already_satisfied

|执行臂|首次未达标|加载 Skill|读取参考|首次修改提议|首次修改调用|首个新候选|终验|成功|停止原因|未执行提议（轮次/token 工具）|
|---|---|---|---|---|---|---|---|---|---|---|
| agent-none | — | — | — | — | — | — | 6/10123 | 是 | finished | — |
| agent-progressive | — | 1/1171 | 2/2449 | — | — | — | 7/12139 | 是 | finished | — |
| agent-progressive-ack | — | 1/1184 | 3/4065 | — | — | — | 7/12364 | 是 | finished | 1/1184 inspect_score；2/2475 load_reference；3/4065 extract_part |

## p2b-w06-page-target · 重复 2 · already_satisfied

|执行臂|首次未达标|加载 Skill|读取参考|首次修改提议|首次修改调用|首个新候选|终验|成功|停止原因|未执行提议（轮次/token 工具）|
|---|---|---|---|---|---|---|---|---|---|---|
| agent-none | — | — | — | — | — | — | 5/7580 | 是 | finished | — |
| agent-progressive | — | 1/1184 | 2/2475 | — | — | — | 7/12165 | 是 | finished | 1/1184 inspect_score；2/2475 inspect_score |
| agent-progressive-ack | — | 1/1184 | 2/2475 | — | — | — | 7/12165 | 是 | finished | 1/1184 inspect_score；2/2475 inspect_score |

## p2b-w08-bounded · 重复 0 · bounded_infeasible

|执行臂|首次未达标|加载 Skill|读取参考|首次修改提议|首次修改调用|首个新候选|终验|成功|停止原因|未执行提议（轮次/token 工具）|
|---|---|---|---|---|---|---|---|---|---|---|
| agent-none | 3/3633 | — | — | 5/8012 | 5/8012 | 5/8012 | 6/10973 | 否 | repeated_action | — |
| agent-progressive | 4/5778 | 1/1184 | 6/10402 | 7/12932 | 7/12932 | 7/12932 | 7/12932 | 否 | token_limit | 1/1184 inspect_score；5/8051 load_reference |
| agent-progressive-ack | 4/6071 | 5/8377 | 6/10792 | 7/13386 | 7/13386 | — | 7/13386 | 否 | token_limit | — |

## p2b-w08-bounded · 重复 1 · bounded_infeasible

|执行臂|首次未达标|加载 Skill|读取参考|首次修改提议|首次修改调用|首个新候选|终验|成功|停止原因|未执行提议（轮次/token 工具）|
|---|---|---|---|---|---|---|---|---|---|---|
| agent-none | 3/3654 | — | — | 5/8041 | 5/8041 | 5/8041 | 7/14341 | 否 | token_limit | — |
| agent-progressive | 5/7365 | 1/1184 | 2/2462 | — | — | — | 8/14795 | 否 | token_limit | 1/1184 inspect_score |
| agent-progressive-ack | 5/7565 | 1/1171 | 3/4024 | — | — | — | 7/12364 | 否 | token_limit | 3/4024 extract_part |

## p2b-w08-bounded · 重复 2 · bounded_infeasible

|执行臂|首次未达标|加载 Skill|读取参考|首次修改提议|首次修改调用|首个新候选|终验|成功|停止原因|未执行提议（轮次/token 工具）|
|---|---|---|---|---|---|---|---|---|---|---|
| agent-none | 3/3654 | — | — | 4/5619 | 4/5619 | 4/5619 | 6/11024 | 否 | repeated_action | — |
| agent-progressive | 3/4275 | 4/6411 | 5/8656 | — | — | — | 7/13941 | 否 | token_limit | — |
| agent-progressive-ack | 5/7535 | 1/1171 | 3/3994 | — | — | — | 7/12334 | 否 | token_limit | — |

## p2b-w08-overcompression · 重复 0 · geometric_recovery

|执行臂|首次未达标|加载 Skill|读取参考|首次修改提议|首次修改调用|首个新候选|终验|成功|停止原因|未执行提议（轮次/token 工具）|
|---|---|---|---|---|---|---|---|---|---|---|
| agent-none | 3/3654 | — | — | 5/7879 | 5/7879 | 5/7879 | 7/13632 | 是 | finished | — |
| agent-progressive | 5/7566 | 1/1171 | 3/4025 | — | — | — | 8/14784 | 否 | token_limit | 2/2462 load_reference |
| agent-progressive-ack | 5/7715 | 2/2610 | 3/4174 | — | — | — | 7/12438 | 否 | token_limit | 7/12438 inspect_layout |

## p2b-w08-overcompression · 重复 1 · geometric_recovery

|执行臂|首次未达标|加载 Skill|读取参考|首次修改提议|首次修改调用|首个新候选|终验|成功|停止原因|未执行提议（轮次/token 工具）|
|---|---|---|---|---|---|---|---|---|---|---|
| agent-none | 3/3633 | — | — | 5/7850 | 5/7850 | 5/7850 | 7/13627 | 是 | finished | 6/10578 inspect_layout |
| agent-progressive | 3/4275 | 4/6357 | 5/8548 | 7/13673 | 7/13673 | — | 7/13673 | 否 | token_limit | — |
| agent-progressive-ack | 5/7882 | 2/2640 | — | — | — | — | 7/12708 | 否 | token_limit | 2/2640 extract_part |

## p2b-w08-overcompression · 重复 2 · geometric_recovery

|执行臂|首次未达标|加载 Skill|读取参考|首次修改提议|首次修改调用|首个新候选|终验|成功|停止原因|未执行提议（轮次/token 工具）|
|---|---|---|---|---|---|---|---|---|---|---|
| agent-none | 3/3633 | — | — | 6/10612 | 6/10612 | 6/10612 | 7/13925 | 是 | token_limit | — |
| agent-progressive | 7/11880 | 1/1184 | 4/5770 | — | — | — | 7/11880 | 否 | token_limit | 1/1184 inspect_score；2/2475 load_reference |
| agent-progressive-ack | 5/7725 | 2/2641 | 3/4205 | — | — | — | 7/12440 | 否 | token_limit | 1/1184 load_skill；7/12440 inspect_layout |

## p2b-w08-page-target · 重复 0 · page_reduction

|执行臂|首次未达标|加载 Skill|读取参考|首次修改提议|首次修改调用|首个新候选|终验|成功|停止原因|未执行提议（轮次/token 工具）|
|---|---|---|---|---|---|---|---|---|---|---|
| agent-none | 3/3633 | — | — | 5/8012 | 5/8012 | 5/8012 | 7/13973 | 是 | finished | — |
| agent-progressive | 4/6071 | 5/8377 | 6/10792 | — | — | — | 7/13334 | 否 | token_limit | — |
| agent-progressive-ack | 5/7514 | 1/1171 | 3/3994 | — | — | — | 7/12305 | 否 | token_limit | — |

## p2b-w08-page-target · 重复 1 · page_reduction

|执行臂|首次未达标|加载 Skill|读取参考|首次修改提议|首次修改调用|首个新候选|终验|成功|停止原因|未执行提议（轮次/token 工具）|
|---|---|---|---|---|---|---|---|---|---|---|
| agent-none | 3/3633 | — | — | 4/5594 | 4/5594 | 4/5594 | 7/14031 | 否 | finished | — |
| agent-progressive | 6/9383 | 1/1184 | 2/2475 | — | — | — | 8/14522 | 否 | token_limit | 1/1184 inspect_score；2/2475 inspect_score |
| agent-progressive-ack | 4/6071 | 5/8377 | 6/10792 | 7/13386 | 7/13386 | — | 7/13386 | 否 | token_limit | — |

## p2b-w08-page-target · 重复 2 · page_reduction

|执行臂|首次未达标|加载 Skill|读取参考|首次修改提议|首次修改调用|首个新候选|终验|成功|停止原因|未执行提议（轮次/token 工具）|
|---|---|---|---|---|---|---|---|---|---|---|
| agent-none | 3/3633 | — | — | 5/8012 | 5/8012 | 5/8012 | 7/14174 | 否 | finished | — |
| agent-progressive | 5/7745 | 2/2610 | 3/4204 | — | — | — | 7/12576 | 否 | token_limit | 3/4204 extract_part；7/12576 inspect_layout |
| agent-progressive-ack | 4/6085 | 3/4316 | 6/10702 | 7/13228 | 7/13228 | — | 7/13228 | 否 | token_limit | 1/1184 load_skill；3/4316 render_part；6/10702 inspect_layout |
