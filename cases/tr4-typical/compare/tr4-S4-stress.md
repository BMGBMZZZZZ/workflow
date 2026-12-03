## tr4-S4-stress（S4，island，stress）

workflow 运行：{'pass1': 'completed', 'pass2': 'completed', 'pass3': 'completed'}；不变量 {'pass1_vs_pass2': True, 'pass1_vs_pass3': True, 'balance_rebinning': True, 'dispatch_vs_ledger': True, 'contracts': True}；tr4 重跑 I01 用时 67.6 s。

### 与入库结果（results/）对照

tr4 重跑与入库的潮流年度指标完全一致。

| 指标 | 入库 | tr4 重跑 | workflow |
|---|---|---|---|
| 能量层 demandMWh | 54022.9 | — | 54022.9 |
| 能量层 servedPct | 96.04 | — | 95.743 |
| 能量层 shedMWh | 2139.5 | — | 2300.0 |
| 能量层 shedHours | 426 | — | 594 |
| 能量层 importMWh | 0.0 | — | 0.0 |
| 能量层 pvUsedPct | 59.24 | — | 59.08 |
| 能量层 socMin | 0.1 | — | 0.11 |
| 能量层 curtailedHours | 1592 | — | 1602 |
| 能量层 shedHoursX | 62 | — | 336 |
| 能量层 shedHoursF | 364 | — | 258 |
| 能量层 servedPct[LOAD_X1] | None | — | 93.399 |
| 能量层 servedPct[LOAD_X2] | None | — | 93.702 |
| 能量层 servedPct[LOAD_F1] | None | — | 97.496 |
| 能量层 servedPct[LOAD_F2] | None | — | 97.496 |
| 能量层 sheds | None | — | 85 |
| 能量层 restores | None | — | 85 |
| 潮流 lossMWh | 316.1 | 316.1 | 313.2 |
| 潮流 vminPu | 0.98128 | 0.98128 | 0.98117 |
| 潮流 vmaxPu | 1.00308 | 1.00308 | 1.0033 |
| 潮流 loadingMaxPct | 81.04 | 81.04 | 81.03 |
| 潮流 loadingMaxBranch | C_PV1 | C_PV1 | C_PV1 |
| 潮流 netShedMWh | 0.0 | 0.0 | None |
| 潮流 netPvCutMWh | 0.0 | 0.0 | None |
| 潮流 capOps | 0 | 0 | None |

### 能量层（逐时 8760 h）

调度分段 9013 段，其中 142 个小时被切负荷、复电或 SOC 边界切成几段（按小时汇总后比较）。

| 量 | 最大偏差 | 发生时刻 h | 偏差超过容差的小时数（功率 1e-05 MW，SOC 1e-06） |
|---|---|---|---|
| demand_mw | 0.0 | 371 | 0 |
| load_mw | 4.829724 | 655 | 425 |
| shed_mw | 4.829724 | 655 | 425 |
| pv_mw | 19.609771737 | 8558 | 21 |
| ess_mw | 19.609771737 | 8558 | 446 |
| grid_mw | 0.0 | 0 | 0 |
| soc | 0.124764982 | 623 | 1255 |

| 年合计 | workflow | tr4 | 差 |
|---|---|---|---|
| demandMWh | 54022.8682 | 54022.8682 | 0.0 |
| servedMWh | 51722.9119 | 51883.4019 | -160.489983 |
| shedMWh | 2299.9563 | 2139.4663 | 160.489983 |
| importMWh | 0.0 | 0.0 | 0.0 |
| pvUsedMWh | 53179.527 | 53326.8353 | -147.308357 |
| pvAvailMWh | 90015.5824 | 90015.5824 | 0.0 |
| socMin | 0.11 | 0.1 | 0.01 |

切负荷小时：workflow 594，tr4 426，同时切 426，仅 workflow 168，仅 tr4 0。

el-banlance 标志（小时数）：{'CURTAILED': 1602, 'LOAD_SHED': 594, 'RESERVE_REACHED': 30}；tr4 状态计数：{'I_ESS_DISCHARGE': 5069, 'I_PV_CHARGE': 1673, 'I_PV_CURTAIL': 1592, 'I_SHED_L2': 364, 'I_SHED_L3': 62}；首个注入偏差小时：352

### 全年潮流（逐时）

控制状态与静态网络一致且能量层注入相同的小时：8314，其余：446（前几个：[352, 353, 354, 355, 356, 357, 366, 367, 368, 369]）

| 量 | 全年最大偏差 | 时刻 h | 控制与注入均一致时最大偏差 | 时刻 h |
|---|---|---|---|---|
| vmin | 0.01537468 | 473 | 0.000227779 | 227 |
| vmax | 0.001126567 | 8558 | 0.000224937 | 227 |
| loadingMax | 28.547756489 | 473 | 1.079825151 | 358 |
| lossMW | 0.067531003 | 1860 | 0.000133311 | 227 |
| slackMW | 23.826712961 | 1500 | 23.826712961 | 1500 |

| 年度指标 | workflow | tr4 重跑 |
|---|---|---|
| lossMWh | 313.23 | 316.1 |
| vmin | [0.98117, 'X2', 210] | [0.98128, 'X1', 7] |
| vmax | [1.0033, 'PV1', 1500] | [1.00308, None, 1500] |
| loadingMax | ('line:C_PV1', 81.02727591382329) | ['C_PV1', 81.04] |
| violationHours | 2.0 | 0 |
| nonConverged | 0 | 0 |

| 支路 | workflow 最大电流 A | 时刻 h | tr4 重跑 A | 时刻 h | 差 A |
|---|---|---|---|---|---|
| TL1 | 74.8 | 210 | 74.8 | 7 | -0.02 |
| TL2 | 74.8 | 210 | 74.8 | 7 | -0.02 |
| C_PV1 | 449.7 | 1500 | 449.8 | 1500 | -0.1 |
| C_PV2 | 449.7 | 1500 | 449.8 | 1500 | -0.1 |
| C_ESS1 | 393.1 | 1500 | 391.8 | 1500 | 1.26 |
| C_ESS2 | 391.9 | 1500 | 391.8 | 1500 | 0.06 |
| LF1 | 249.4 | 210 | 249.3 | 7 | 0.06 |
| FX1 | 114.6 | 210 | 114.5 | 7 | 0.06 |
| LF2 | 249.4 | 210 | 249.3 | 7 | 0.06 |
| FX2 | 114.6 | 210 | 114.5 | 7 | 0.06 |

### 三相短路（I01）

workflow 方法：最大 iec60909_not_applicable：限流估算；最小 iec60909_not_applicable：限流估算。

| 母线 | wf max kA | tr4 max kA | 相对差 | wf min kA | tr4 min kA | 相对差 |
|---|---|---|---|---|---|---|
| ESS1 | 2.474 | 2.75 | -0.1002 | 0.454 | 0.454 | -0.0008 |
| ESS2 | 2.474 | 2.75 | -0.1002 | 0.454 | 0.454 | -0.0008 |
| F1 | 8.248 | 8.685 | -0.0503 | 1.512 | 1.512 | 0.0001 |
| F2 | 8.248 | 8.685 | -0.0503 | 1.512 | 1.512 | 0.0001 |
| H1 | 2.474 | 2.746 | -0.0989 | 0.454 | 0.454 | -0.0008 |
| H2 | 2.474 | 2.746 | -0.0989 | 0.454 | 0.454 | -0.0008 |
| L1 | 8.248 | 8.774 | -0.06 | 1.512 | 1.512 | 0.0001 |
| L2 | 8.248 | 8.774 | -0.06 | 1.512 | 1.512 | 0.0001 |
| PV1 | 2.474 | 2.743 | -0.0979 | 0.454 | 0.454 | -0.0008 |
| PV2 | 2.474 | 2.743 | -0.0979 | 0.454 | 0.454 | -0.0008 |
| S1 | 2.474 | 2.75 | -0.1002 | 0.454 | 0.454 | -0.0008 |
| S2 | 2.474 | 2.75 | -0.1002 | 0.454 | 0.454 | -0.0008 |
| X1 | 8.248 | 8.591 | -0.0399 | 1.512 | 1.512 | 0.0001 |
| X2 | 8.248 | 8.591 | -0.0399 | 1.512 | 1.512 | 0.0001 |

perunit 与 pandapower 交叉校核：{'max': {'engine': 'pandapower', 'status': 'iec60909_not_applicable', 'error': 'ZeroDivisionError: division by zero'}, 'min': {'engine': 'pandapower', 'status': 'iec60909_not_applicable', 'error': 'ZeroDivisionError: division by zero'}}

### 保护灵敏度（过流Ⅲ段，I01）

workflow 按保护所在支路流过的电流（branch）；tr4 结论取 I01 所在保护区、全部方式的最小值。“母线折算”列按 tr4 I01 母线两相最小电流除以定值，校核点有其它馈入时会高估，仅作参考。

| 保护 | 支路 | 校核点 | 定值 A | wf 支路 I_k3 kA | wf 母线 I_k3 kA | wf K_sen | tr4 母线折算 K | tr4 结论（无解方式） | tr4 依据 |
|---|---|---|---|---|---|---|---|---|---|

### 运行方式

workflow：128 组合 → 合法 15；tr4：含接地开关合法 34，主回路去重 11；共同 9。

- 仅 tr4 合法：{'BC35': 1, 'TL1': 1, 'TL2': 0, 'BCH': 0, 'T1': 1, 'T2': 0, 'BC10': 1}（tr4 ['I23', 'I24', 'I25', 'I26']；workflow 判 ['DEAD_BUS']）
- 仅 tr4 合法：{'BC35': 1, 'TL1': 0, 'TL2': 1, 'BCH': 0, 'T1': 0, 'T2': 1, 'BC10': 1}（tr4 ['I31', 'I32', 'I33', 'I34']；workflow 判 ['DEAD_BUS']）
- 仅 workflow 合法：{'BC35': 1, 'TL1': 1, 'TL2': 1, 'BCH': 0, 'T1': 1, 'T2': 0, 'BC10': 1}（island）
- 仅 workflow 合法：{'BC35': 1, 'TL1': 1, 'TL2': 1, 'BCH': 0, 'T1': 0, 'T2': 1, 'BC10': 1}（island）
- 仅 workflow 合法：{'BC35': 1, 'TL1': 1, 'TL2': 0, 'BCH': 1, 'T1': 1, 'T2': 0, 'BC10': 1}（island）
- 仅 workflow 合法：{'BC35': 1, 'TL1': 1, 'TL2': 0, 'BCH': 0, 'T1': 1, 'T2': 1, 'BC10': 1}（island）
- 仅 workflow 合法：{'BC35': 1, 'TL1': 0, 'TL2': 1, 'BCH': 1, 'T1': 0, 'T2': 1, 'BC10': 1}（island）
- 仅 workflow 合法：{'BC35': 1, 'TL1': 0, 'TL2': 1, 'BCH': 0, 'T1': 1, 'T2': 1, 'BC10': 1}（island）

### N-1（I01）

workflow 覆盖：{'networkStates': 1, 'intervals': 9068, 'intervalsSelected': 95, 'solves': 1615, 'notConverged': 0}；事故后越限 46 条。

| 退出元件 | tr4 后继 | tr4 操作 | tr4 结论 | tr4 后继方式全年潮流：网络切负荷 MWh / h，最重 % | workflow 事故 | workflow 结论 | 转供操作 | 备自投联切 | 开关位置同 tr4 后继 | 失负荷 MW（转供期间短时失电） | 转供后最重元件 % | 转供后主变最大负载率 % |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| BC35 | I03 | 合 BCH | 可转供 | 0 / 0，C_PV2 81.09 | tie:BC35 | violations | 合 BCH | — | True | 0.0（4.14） | ['source:PV1', 109.4] | ['trafo:T1', 36.3] |
| TL1 | I09 | 合 BCH | 可转供 | 0 / 0，C_PV1 81.04 | line:TL1 | violations | 合 BCH | — | True | 0.0（4.14） | ['source:PV1', 109.4] | ['trafo:T2', 36.3] |
| TL2 | I07 | 合 BCH | 可转供 | 0 / 0，C_PV1 81.04 | line:TL2 | violations | 合 BCH | — | True | 0.0（4.14） | ['source:PV1', 109.4] | ['trafo:T2', 36.3] |
| T1 | I31 | 合 BC10 | 可转供 | 0 / 0，C_PV1 81.04 | trafo:T1 | violations | 合 BC10，断 TL1 | LOAD_X1、LOAD_X2 | True | 3.68（2.3） | ['source:PV1', 109.4] | ['trafo:T2', 39.3] |
| T2 | I23 | 合 BC10 | 可转供 | 0 / 0，C_PV1 81.04 | trafo:T2 | violations | 合 BC10，断 TL2 | LOAD_X1、LOAD_X2 | True | 3.68（2.3） | ['source:PV1', 109.4] | ['trafo:T1', 39.3] |

| 支路 | 正常最大 A | N-1 最大 A | N-1 由 | 整定基础值 A（×K_ss） | tr4 I_L.max A（场景） | tr4 含 N-1 A |
|---|---|---|---|---|---|---|
| line:C_ESS1 | 393.1 | 783.5 | line:C_ESS2 | 1175.3 | 391.8（stress） | 391.9 |
| line:C_ESS2 | 391.9 | 783.5 | line:C_ESS1 | 1175.3 | 391.8（stress） | 391.9 |
| line:C_PV1 | 449.7 | 450.0 | tie:BC35 | 674.9 | 449.8（stress） | 449.8 |
| line:C_PV2 | 449.7 | 449.8 | line:C_PV1 | 674.7 | 449.8（stress） | 450.1 |
| line:FX1 | 114.6 | 114.7 | line:TL1 | 172.0 | 114.5（stress） | 116.4 |
| line:FX2 | 114.6 | 114.7 | line:TL1 | 172.0 | 114.5（stress） | 116.4 |
| line:LF1 | 249.4 | 249.6 | line:TL1 | 374.4 | 249.3（stress） | 253.5 |
| line:LF2 | 249.4 | 249.6 | line:TL1 | 374.4 | 249.3（stress） | 253.5 |
| line:TL1 | 74.8 | 149.7 | line:TL2 | 224.6 | 74.8（stress） | 152.0 |
| line:TL2 | 74.8 | 149.7 | line:TL1 | 224.6 | 74.8（stress） | 152.0 |
| switch:BC10 | None | 135.0 | trafo:T2 | 202.5 | None（None） | None |
| switch:BC35 | 23.9 | 391.8 | line:C_ESS1 | 587.6 | 23.9（stress） | 90.9 |
| switch:BCH | None | 74.9 | line:TL2 | 112.3 | None（None） | None |
| trafo:T1:hv | 74.8 | 81.0 | trafo:T2 | 121.5 | 74.8（stress） | 152.0 |
| trafo:T1:lv | 249.3 | 270.1 | trafo:T2 | 405.1 | None（None） | None |
| trafo:T2:hv | 74.8 | 81.0 | trafo:T1 | 121.5 | 74.8（stress） | 152.0 |
| trafo:T2:lv | 249.3 | 270.1 | trafo:T1 | 405.1 | None（None） | None |
