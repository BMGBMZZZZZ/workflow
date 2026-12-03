## tr4-S4-base（S4，island，base）

workflow 运行：{'pass1': 'completed', 'pass2': 'completed', 'pass3': 'completed'}；不变量 {'pass1_vs_pass2': True, 'pass1_vs_pass3': True, 'balance_rebinning': True, 'dispatch_vs_ledger': True, 'contracts': True}；tr4 重跑 I01 用时 66.6 s。

### 与入库结果（results/）对照

tr4 重跑与入库的潮流年度指标完全一致。

| 指标 | 入库 | tr4 重跑 | workflow |
|---|---|---|---|
| 能量层 demandMWh | 46976.4 | — | 46976.4 |
| 能量层 servedPct | 99.186 | — | 99.066 |
| 能量层 shedMWh | 382.5 | — | 438.9 |
| 能量层 shedHours | 85 | — | 138 |
| 能量层 importMWh | 0.0 | — | 0.0 |
| 能量层 pvUsedPct | 53.69 | — | 53.63 |
| 能量层 socMin | 0.1 | — | 0.11 |
| 能量层 curtailedHours | 1857 | — | 1859 |
| 能量层 shedHoursX | 15 | — | 86 |
| 能量层 shedHoursF | 70 | — | 52 |
| 能量层 servedPct[LOAD_X1] | None | — | 98.477 |
| 能量层 servedPct[LOAD_X2] | None | — | 98.553 |
| 能量层 servedPct[LOAD_F1] | None | — | 99.506 |
| 能量层 servedPct[LOAD_F2] | None | — | 99.506 |
| 能量层 sheds | None | — | 25 |
| 能量层 restores | None | — | 25 |
| 潮流 lossMWh | 249.0 | 249.0 | 248.5 |
| 潮流 vminPu | 0.98382 | 0.98382 | 0.98373 |
| 潮流 vmaxPu | 1.00282 | 1.00282 | 1.00302 |
| 潮流 loadingMaxPct | 74.1 | 74.1 | 74.08 |
| 潮流 loadingMaxBranch | C_PV1 | C_PV1 | C_PV1 |
| 潮流 netShedMWh | 0.0 | 0.0 | None |
| 潮流 netPvCutMWh | 0.0 | 0.0 | None |
| 潮流 capOps | 0 | 0 | None |

### 能量层（逐时 8760 h）

调度分段 8836 段，其中 41 个小时被切负荷、复电或 SOC 边界切成几段（按小时汇总后比较）。

| 量 | 最大偏差 | 发生时刻 h | 偏差超过容差的小时数（功率 1e-05 MW，SOC 1e-06） |
|---|---|---|---|
| demand_mw | 0.0 | 7 | 0 |
| load_mw | 4.19976 | 8263 | 107 |
| shed_mw | 4.19976 | 8263 | 107 |
| pv_mw | 11.80381222 | 1741 | 7 |
| ess_mw | 11.80381222 | 1741 | 114 |
| grid_mw | 0.0 | 0 | 0 |
| soc | 0.096370807 | 8223 | 348 |

| 年合计 | workflow | tr4 | 差 |
|---|---|---|---|
| demandMWh | 46976.4071 | 46976.4071 | 0.0 |
| servedMWh | 46537.4671 | 46593.9399 | -56.472787 |
| shedMWh | 438.94 | 382.4672 | 56.472787 |
| importMWh | 0.0 | 0.0 | 0.0 |
| pvUsedMWh | 47869.2556 | 47924.2959 | -55.040354 |
| pvAvailMWh | 89259.9217 | 89259.9217 | 0.0 |
| socMin | 0.11 | 0.1 | 0.01 |

切负荷小时：workflow 138，tr4 85，同时切 85，仅 workflow 53，仅 tr4 0。

el-banlance 标志（小时数）：{'CURTAILED': 1859, 'LOAD_SHED': 138, 'RESERVE_REACHED': 9}；tr4 状态计数：{'I_ESS_DISCHARGE': 5256, 'I_PV_CURTAIL': 1857, 'I_PV_CHARGE': 1562, 'I_SHED_L2': 70, 'I_SHED_L3': 15}；首个注入偏差小时：360

### 全年潮流（逐时）

控制状态与静态网络一致且能量层注入相同的小时：8646，其余：114（前几个：[360, 361, 362, 363, 364, 365, 366, 367, 368, 369]）

| 量 | 全年最大偏差 | 时刻 h | 控制与注入均一致时最大偏差 | 时刻 h |
|---|---|---|---|---|
| vmin | 0.009110993 | 8263 | 0.000206127 | 1500 |
| vmax | 0.00066464 | 1741 | 0.000202578 | 1500 |
| loadingMax | 15.856332026 | 1050 | 1.079825151 | 1054 |
| lossMW | 0.030482567 | 8263 | 0.000109294 | 1500 |
| slackMW | 21.934961294 | 1500 | 21.934961294 | 1500 |

| 年度指标 | workflow | tr4 重跑 |
|---|---|---|
| lossMWh | 248.52 | 249.0 |
| vmin | [0.98373, 'X1', 210] | [0.98382, 'X1', 7] |
| vmax | [1.00302, 'PV1', 1500] | [1.00282, None, 1500] |
| loadingMax | ('line:C_PV1', 74.08157439069099) | ['C_PV1', 74.1] |
| violationHours | 0 | 0 |
| nonConverged | 0 | 0 |

| 支路 | workflow 最大电流 A | 时刻 h | tr4 重跑 A | 时刻 h | 差 A |
|---|---|---|---|---|---|
| TL1 | 64.9 | 210 | 64.8 | 7 | 0.05 |
| TL2 | 64.9 | 210 | 64.8 | 7 | 0.05 |
| C_PV1 | 411.2 | 1500 | 411.2 | 1500 | -0.05 |
| C_PV2 | 411.2 | 1500 | 411.2 | 1500 | -0.05 |
| C_ESS1 | 361.8 | 1500 | 360.8 | 1500 | 1.05 |
| C_ESS2 | 360.6 | 1500 | 360.8 | 1500 | -0.16 |
| LF1 | 216.3 | 210 | 216.3 | 7 | -0.02 |
| FX1 | 99.4 | 210 | 99.4 | 7 | -0.04 |
| LF2 | 216.3 | 210 | 216.3 | 7 | -0.02 |
| FX2 | 99.4 | 210 | 99.4 | 7 | -0.04 |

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

workflow 覆盖：{'networkStates': 1, 'intervals': 8847, 'intervalsSelected': 95, 'solves': 1615, 'notConverged': 0}；事故后越限 8 条。

| 退出元件 | tr4 后继 | tr4 操作 | tr4 结论 | tr4 后继方式全年潮流：网络切负荷 MWh / h，最重 % | workflow 事故 | workflow 结论 | 转供操作 | 备自投联切 | 开关位置同 tr4 后继 | 失负荷 MW（转供期间短时失电） | 转供后最重元件 % | 转供后主变最大负载率 % |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| BC35 | I03 | 合 BCH | 可转供 | 0 / 0，C_PV2 74.13 | tie:BC35 | ok | 合 BCH | — | True | 0.0（3.6） | ['source:PV1', 100.0] | ['trafo:T1', 31.5] |
| TL1 | I09 | 合 BCH | 可转供 | 0 / 0，C_PV1 74.1 | line:TL1 | ok | 合 BCH | — | True | 0.0（3.6） | ['source:PV1', 100.0] | ['trafo:T1', 31.5] |
| TL2 | I07 | 合 BCH | 可转供 | 0 / 0，C_PV1 74.1 | line:TL2 | ok | 合 BCH | — | True | 0.0（3.6） | ['source:PV1', 100.0] | ['trafo:T1', 31.5] |
| T1 | I31 | 合 BC10 | 可转供 | 0 / 0，C_PV1 74.1 | trafo:T1 | ok | 合 BC10，断 TL1 | LOAD_X1、LOAD_X2 | True | 3.2（2.0） | ['source:PV1', 100.0] | ['trafo:T2', 34.1] |
| T2 | I23 | 合 BC10 | 可转供 | 0 / 0，C_PV1 74.1 | trafo:T2 | ok | 合 BC10，断 TL2 | LOAD_X1、LOAD_X2 | True | 3.2（2.0） | ['source:PV1', 100.0] | ['trafo:T1', 34.1] |

| 支路 | 正常最大 A | N-1 最大 A | N-1 由 | 整定基础值 A（×K_ss） | tr4 I_L.max A（场景） | tr4 含 N-1 A |
|---|---|---|---|---|---|---|
| line:C_ESS1 | 361.8 | 721.4 | line:C_ESS2 | 1082.2 | 391.8（stress） | 391.9 |
| line:C_ESS2 | 360.6 | 721.4 | line:C_ESS1 | 1082.2 | 391.8（stress） | 391.9 |
| line:C_PV1 | 411.2 | 411.3 | tie:BC35 | 617.0 | 449.8（stress） | 449.8 |
| line:C_PV2 | 411.2 | 411.2 | line:C_PV1 | 616.8 | 449.8（stress） | 450.1 |
| line:FX1 | 99.4 | 99.4 | line:TL1 | 149.2 | 114.5（stress） | 116.4 |
| line:FX2 | 99.4 | 99.4 | line:TL1 | 149.2 | 114.5（stress） | 116.4 |
| line:LF1 | 216.3 | 216.5 | line:TL1 | 324.7 | 249.3（stress） | 253.5 |
| line:LF2 | 216.3 | 216.5 | line:TL1 | 324.7 | 249.3（stress） | 253.5 |
| line:TL1 | 64.9 | 129.8 | line:TL2 | 194.7 | 74.8（stress） | 152.0 |
| line:TL2 | 64.9 | 129.8 | line:TL1 | 194.7 | 74.8（stress） | 152.0 |
| switch:BC10 | None | 117.1 | trafo:T1 | 175.7 | None（None） | None |
| switch:BC35 | 19.7 | 360.7 | line:C_ESS1 | 541.1 | 23.9（stress） | 90.9 |
| switch:BCH | None | 64.9 | line:TL2 | 97.4 | None（None） | None |
| trafo:T1:hv | 64.9 | 70.3 | trafo:T2 | 105.4 | 74.8（stress） | 152.0 |
| trafo:T1:lv | 216.2 | 234.3 | trafo:T2 | 351.4 | None（None） | None |
| trafo:T2:hv | 64.9 | 70.3 | trafo:T1 | 105.4 | 74.8（stress） | 152.0 |
| trafo:T2:lv | 216.2 | 234.3 | trafo:T1 | 351.4 | None（None） | None |
