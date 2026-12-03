## tr4-S8-stress（S8，island，stress）

workflow 运行：{'pass1': 'completed', 'pass2': 'completed', 'pass3': 'completed'}；不变量 {'pass1_vs_pass2': True, 'pass1_vs_pass3': True, 'balance_rebinning': True, 'dispatch_vs_ledger': True, 'contracts': True}；tr4 重跑 I01 用时 95.1 s。

### 与入库结果（results/）对照

tr4 重跑与入库的潮流年度指标完全一致。

| 指标 | 入库 | tr4 重跑 | workflow |
|---|---|---|---|
| 能量层 demandMWh | 21609.1 | — | 21609.1 |
| 能量层 servedPct | 96.04 | — | 95.743 |
| 能量层 shedMWh | 855.8 | — | 920.0 |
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
| 潮流 lossMWh | 138.0 | 138.0 | 138.0 |
| 潮流 vminPu | 0.99841 | 0.99841 | 0.99792 |
| 潮流 vmaxPu | 1.01239 | 1.01239 | 1.01408 |
| 潮流 loadingMaxPct | 99.59 | 99.59 | 106.89 |
| 潮流 loadingMaxBranch | C_PV1 | C_PV1 | C_PV1 |
| 潮流 netShedMWh | 0.0 | 0.0 | None |
| 潮流 netPvCutMWh | 2.7 | 2.7 | None |
| 潮流 capOps | 0 | 0 | None |

### 能量层（逐时 8760 h）

调度分段 9013 段，其中 142 个小时被切负荷、复电或 SOC 边界切成几段（按小时汇总后比较）。

| 量 | 最大偏差 | 发生时刻 h | 偏差超过容差的小时数（功率 1e-05 MW，SOC 1e-06） |
|---|---|---|---|
| demand_mw | 0.0 | 9 | 0 |
| load_mw | 1.9318896 | 655 | 425 |
| shed_mw | 1.9318896 | 655 | 425 |
| pv_mw | 7.84390913 | 8558 | 26 |
| ess_mw | 7.84390913 | 8558 | 451 |
| grid_mw | 0.0 | 0 | 0 |
| soc | 0.124764982 | 615 | 1280 |

| 年合计 | workflow | tr4 | 差 |
|---|---|---|---|
| demandMWh | 21609.1473 | 21609.1473 | 0.0 |
| servedMWh | 20689.1648 | 20753.3608 | -64.195998 |
| shedMWh | 919.9825 | 855.7865 | 64.195998 |
| importMWh | 0.0 | 0.0 | 0.0 |
| pvUsedMWh | 21271.8108 | 21330.7341 | -58.923349 |
| pvAvailMWh | 36006.233 | 36006.233 | 0.0 |
| socMin | 0.11 | 0.1 | 0.01 |

切负荷小时：workflow 594，tr4 426，同时切 426，仅 workflow 168，仅 tr4 0。

el-banlance 标志（小时数）：{'CURTAILED': 1602, 'LOAD_SHED': 594, 'RESERVE_REACHED': 30}；tr4 状态计数：{'I_ESS_DISCHARGE': 5069, 'I_PV_CHARGE': 1674, 'I_PV_CURTAIL': 1591, 'I_SHED_L2': 364, 'I_SHED_L3': 62}；首个注入偏差小时：352

### 全年潮流（逐时）

控制状态与静态网络一致且能量层注入相同的小时：8309，其余：451（前几个：[352, 353, 354, 355, 356, 357, 366, 367, 368, 369]）

| 量 | 全年最大偏差 | 时刻 h | 控制与注入均一致时最大偏差 | 时刻 h |
|---|---|---|---|---|
| vmin | 0.0016552 | 473 | 0.000860286 | 227 |
| vmax | 0.004935769 | 8558 | 0.000849703 | 227 |
| loadingMax | 38.436535984 | 8558 | 4.95214608 | 6415 |
| lossMW | 0.117623063 | 1860 | 0.000861605 | 227 |
| slackMW | 9.489024564 | 1500 | 8.960777445 | 227 |

| 年度指标 | workflow | tr4 重跑 |
|---|---|---|
| lossMWh | 137.97 | 138.0 |
| vmin | [0.99792, 'X1', 210] | [0.99841, 'X1', 6727] |
| vmax | [1.01408, 'PV1', 1500] | [1.01239, None, 1500] |
| loadingMax | ('line:C_PV1', 106.88743052894532) | ['C_PV1', 99.59] |
| violationHours | 2.0 | 0 |
| nonConverged | 0 | 0 |

| 支路 | workflow 最大电流 A | 时刻 h | tr4 重跑 A | 时刻 h | 差 A |
|---|---|---|---|---|---|
| C_PV1 | 593.2 | 1500 | 552.7 | 1500 | 40.53 |
| C_PV2 | 593.2 | 1500 | 552.7 | 1500 | 40.53 |
| C_ESS1 | 524.3 | 1500 | 486.5 | 227 | 37.76 |
| C_ESS2 | 514.4 | 1500 | 486.5 | 227 | 27.93 |
| LF1 | 98.0 | 210 | 98.0 | 7 | 0.04 |
| FX1 | 45.1 | 210 | 45.0 | 7 | 0.06 |
| LF2 | 98.0 | 210 | 98.0 | 7 | 0.04 |
| FX2 | 45.1 | 210 | 45.0 | 7 | 0.06 |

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

workflow 覆盖：{'networkStates': 1, 'intervals': 9068, 'intervalsSelected': 95, 'solves': 1235, 'notConverged': 0}；事故后越限 54 条。

| 退出元件 | tr4 后继 | tr4 操作 | tr4 结论 | tr4 后继方式全年潮流：网络切负荷 MWh / h，最重 % | workflow 事故 | workflow 结论 | 转供操作 | 备自投联切 | 开关位置同 tr4 后继 | 失负荷 MW（转供期间短时失电） | 转供后最重元件 % | 转供后主变最大负载率 % |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| BC10 | — | — | 失去单岛供电（部分或全部负荷失电） | — | tie:BC10 | violations | — | — | None | 1.656（0.0） | ['source:PV2', 109.4] | — |

| 支路 | 正常最大 A | N-1 最大 A | N-1 由 | 整定基础值 A（×K_ss） | tr4 I_L.max A（场景） | tr4 含 N-1 A |
|---|---|---|---|---|---|---|
| line:C_ESS1 | 524.3 | 1033.6 | line:C_ESS2 | 1550.3 | 486.5（stress） | 486.5 |
| line:C_ESS2 | 514.4 | 1033.6 | line:C_ESS1 | 1550.3 | 486.5（stress） | 486.5 |
| line:C_PV1 | 593.2 | 593.6 | line:C_PV2 | 890.4 | 552.7（stress） | 552.7 |
| line:C_PV2 | 593.2 | 593.6 | line:C_PV1 | 890.4 | 552.7（stress） | 552.7 |
| line:FX1 | 45.1 | 45.1 | line:C_ESS1 | 67.6 | 45.0（stress） | 45.0 |
| line:FX2 | 45.1 | 45.1 | line:C_ESS1 | 67.6 | 45.0（stress） | 45.0 |
| line:LF1 | 98.0 | 98.1 | line:C_ESS1 | 147.1 | 98.0（stress） | 98.0 |
| line:LF2 | 98.0 | 98.1 | line:C_ESS1 | 147.1 | 98.0（stress） | 98.0 |
| switch:BC10 | 45.4 | 516.8 | line:C_ESS2 | 775.2 | 43.2（stress） | 43.2 |
