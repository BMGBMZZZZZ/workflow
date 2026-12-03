## tr4-S8-base（S8，island，base）

workflow 运行：{'pass1': 'completed', 'pass2': 'completed', 'pass3': 'completed'}；不变量 {'pass1_vs_pass2': True, 'pass1_vs_pass3': True, 'balance_rebinning': True, 'dispatch_vs_ledger': True, 'contracts': True}；tr4 重跑 I01 用时 93.3 s。

### 与入库结果（results/）对照

tr4 重跑与入库的潮流年度指标完全一致。

| 指标 | 入库 | tr4 重跑 | workflow |
|---|---|---|---|
| 能量层 demandMWh | 18790.6 | — | 18790.6 |
| 能量层 servedPct | 99.186 | — | 99.066 |
| 能量层 shedMWh | 153.0 | — | 175.6 |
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
| 潮流 lossMWh | 112.2 | 112.2 | 112.6 |
| 潮流 vminPu | 0.99862 | 0.99862 | 0.9982 |
| 潮流 vmaxPu | 1.01218 | 1.01218 | 1.01294 |
| 潮流 loadingMaxPct | 97.88 | 97.88 | 97.81 |
| 潮流 loadingMaxBranch | C_PV1 | C_PV1 | C_PV1 |
| 潮流 netShedMWh | 0.0 | 0.0 | None |
| 潮流 netPvCutMWh | 0.0 | 0.0 | None |
| 潮流 capOps | 0 | 0 | None |

### 能量层（逐时 8760 h）

调度分段 8836 段，其中 41 个小时被切负荷、复电或 SOC 边界切成几段（按小时汇总后比较）。

| 量 | 最大偏差 | 发生时刻 h | 偏差超过容差的小时数（功率 1e-05 MW，SOC 1e-06） |
|---|---|---|---|
| demand_mw | 0.0 | 991 | 0 |
| load_mw | 1.679904 | 8263 | 107 |
| shed_mw | 1.679904 | 8263 | 107 |
| pv_mw | 4.721525488 | 1741 | 7 |
| ess_mw | 4.721525488 | 1741 | 114 |
| grid_mw | 0.0 | 0 | 0 |
| soc | 0.096370803 | 8223 | 348 |

| 年合计 | workflow | tr4 | 差 |
|---|---|---|---|
| demandMWh | 18790.5629 | 18790.5629 | 0.0 |
| servedMWh | 18614.9868 | 18637.576 | -22.589118 |
| shedMWh | 175.576 | 152.9869 | 22.589118 |
| importMWh | 0.0 | 0.0 | 0.0 |
| pvUsedMWh | 19147.7022 | 19169.7184 | -22.016146 |
| pvAvailMWh | 35703.9687 | 35703.9687 | 0.0 |
| socMin | 0.11 | 0.1 | 0.01 |

切负荷小时：workflow 138，tr4 85，同时切 85，仅 workflow 53，仅 tr4 0。

el-banlance 标志（小时数）：{'CURTAILED': 1859, 'LOAD_SHED': 138, 'RESERVE_REACHED': 9}；tr4 状态计数：{'I_ESS_DISCHARGE': 5256, 'I_PV_CURTAIL': 1857, 'I_PV_CHARGE': 1562, 'I_SHED_L2': 70, 'I_SHED_L3': 15}；首个注入偏差小时：360

### 全年潮流（逐时）

控制状态与静态网络一致且能量层注入相同的小时：8646，其余：114（前几个：[360, 361, 362, 363, 364, 365, 366, 367, 368, 369]）

| 量 | 全年最大偏差 | 时刻 h | 控制与注入均一致时最大偏差 | 时刻 h |
|---|---|---|---|---|
| vmin | 0.001048674 | 370 | 0.000765201 | 1500 |
| vmax | 0.002965061 | 1741 | 0.000755589 | 1500 |
| loadingMax | 23.243867526 | 1741 | 4.281660227 | 7663 |
| lossMW | 0.0332072 | 8269 | 0.000738978 | 1500 |
| slackMW | 8.774679778 | 1500 | 8.774679778 | 1500 |

| 年度指标 | workflow | tr4 重跑 |
|---|---|---|
| lossMWh | 112.58 | 112.2 |
| vmin | [0.9982, 'X1', 210] | [0.99862, 'X1', 7] |
| vmax | [1.01294, 'PV1', 1500] | [1.01218, None, 1500] |
| loadingMax | ('line:C_PV1', 97.80799871173491) | ['C_PV1', 97.88] |
| violationHours | 0 | 0 |
| nonConverged | 0 | 0 |

| 支路 | workflow 最大电流 A | 时刻 h | tr4 重跑 A | 时刻 h | 差 A |
|---|---|---|---|---|---|
| C_PV1 | 542.8 | 1500 | 543.2 | 1500 | -0.37 |
| C_PV2 | 542.8 | 1500 | 543.2 | 1500 | -0.37 |
| C_ESS1 | 482.6 | 1500 | 476.7 | 1500 | 5.91 |
| C_ESS2 | 474.0 | 1500 | 476.7 | 1500 | -2.68 |
| LF1 | 85.2 | 210 | 85.2 | 7 | 0.02 |
| FX1 | 39.2 | 210 | 39.2 | 7 | -0.03 |
| LF2 | 85.2 | 210 | 85.2 | 7 | 0.02 |
| FX2 | 39.2 | 210 | 39.2 | 7 | -0.03 |

### 三相短路（I01）

workflow 方法：最大 iec60909_not_applicable：限流估算；最小 iec60909_not_applicable：限流估算。断面内供电中的电动机：M1、M2（只进最大方式）。

| 母线 | wf max kA | tr4 max kA | 相对差 | wf min kA | tr4 min kA | 相对差 |
|---|---|---|---|---|---|---|
| ESS1 | 4.272 | 4.255 | 0.004 | 0.605 | 0.605 | -0.0003 |
| ESS2 | 4.272 | 4.255 | 0.004 | 0.605 | 0.605 | -0.0003 |
| F1 | 4.272 | 4.223 | 0.0116 | 0.605 | 0.605 | -0.0003 |
| F2 | 4.272 | 4.223 | 0.0116 | 0.605 | 0.605 | -0.0003 |
| L1 | 4.272 | 4.268 | 0.0009 | 0.605 | 0.605 | -0.0003 |
| L2 | 4.272 | 4.268 | 0.0009 | 0.605 | 0.605 | -0.0003 |
| PV1 | 4.272 | 4.143 | 0.0311 | 0.605 | 0.605 | -0.0003 |
| PV2 | 4.272 | 4.143 | 0.0311 | 0.605 | 0.605 | -0.0003 |
| X1 | 4.272 | 4.175 | 0.0232 | 0.605 | 0.605 | -0.0003 |
| X2 | 4.272 | 4.175 | 0.0232 | 0.605 | 0.605 | -0.0003 |

perunit 与 pandapower 交叉校核：{'max': {'engine': 'pandapower', 'status': 'iec60909_not_applicable', 'error': 'ZeroDivisionError: division by zero'}, 'min': {'engine': 'pandapower', 'status': 'iec60909_not_applicable', 'error': 'ZeroDivisionError: division by zero'}}

### 保护灵敏度（过流Ⅲ段，I01）

workflow 按保护所在支路流过的电流（branch）；tr4 结论取 I01 所在保护区、全部方式的最小值。“母线折算”列按 tr4 I01 母线两相最小电流除以定值，校核点有其它馈入时会高估，仅作参考。

| 保护 | 支路 | 校核点 | 定值 A | wf 支路 I_k3 kA | wf 母线 I_k3 kA | wf K_sen | tr4 母线折算 K | tr4 结论（无解方式） | tr4 依据 |
|---|---|---|---|---|---|---|---|---|---|

### 运行方式

workflow：2 组合 → 合法 1；tr4：含接地开关合法 2，主回路去重 1；共同 1。


### N-1（I01）

workflow 覆盖：{'networkStates': 1, 'intervals': 8847, 'intervalsSelected': 95, 'solves': 1235, 'notConverged': 0}；事故后越限 8 条。

| 退出元件 | tr4 后继 | tr4 操作 | tr4 结论 | tr4 后继方式全年潮流：网络切负荷 MWh / h，最重 % | workflow 事故 | workflow 结论 | 转供操作 | 备自投联切 | 开关位置同 tr4 后继 | 失负荷 MW（转供期间短时失电） | 转供后最重元件 % | 转供后主变最大负载率 % |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| BC10 | — | — | 失去单岛供电（部分或全部负荷失电） | — | tie:BC10 | ok | — | — | None | 1.44（0.0） | ['source:PV2', 100.0] | — |

| 支路 | 正常最大 A | N-1 最大 A | N-1 由 | 整定基础值 A（×K_ss） | tr4 I_L.max A（场景） | tr4 含 N-1 A |
|---|---|---|---|---|---|---|
| line:C_ESS1 | 482.6 | 952.5 | line:C_ESS2 | 1428.7 | 486.5（stress） | 486.5 |
| line:C_ESS2 | 474.0 | 952.5 | line:C_ESS1 | 1428.7 | 486.5（stress） | 486.5 |
| line:C_PV1 | 542.8 | 543.1 | line:C_PV2 | 814.7 | 552.7（stress） | 552.7 |
| line:C_PV2 | 542.8 | 543.1 | line:C_PV1 | 814.7 | 552.7（stress） | 552.7 |
| line:FX1 | 39.2 | 39.2 | line:C_ESS1 | 58.8 | 45.0（stress） | 45.0 |
| line:FX2 | 39.2 | 39.2 | line:C_ESS1 | 58.8 | 45.0（stress） | 45.0 |
| line:LF1 | 85.2 | 85.2 | line:C_ESS1 | 127.9 | 98.0（stress） | 98.0 |
| line:LF2 | 85.2 | 85.2 | line:C_ESS1 | 127.9 | 98.0（stress） | 98.0 |
| switch:BC10 | 38.7 | 476.2 | line:C_ESS2 | 714.4 | 43.2（stress） | 43.2 |
