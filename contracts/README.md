# 契约（contracts）

> 版本 v0.1（初版，本次新增）

各阶段之间只通过这些 JSON 结构交接。格式为 JSON Schema 2020-12，由 `wf/contracts.py`（jsonschema 4.25.1）校验，结果写进 `run-manifest.json` 的 `contracts` 和 `invariants.contracts`。

| 契约 | 生产方 | 使用方 | 校验时机 | 违约时 |
|---|---|---|---|---|
| `case.v1` | 人工编写（`cases/*/case.json`） | 编排器 | 运行开始 | 立即停止（退出码 1） |
| `network-binding.v1` | 人工编写（`cases/*/binding.json`） | 签发网络描述、求解 | 运行开始 | 立即停止（退出码 1） |
| `network-report.v1` | network.solve（perunit） | 平衡、前端 | 写出后 | 记入清单，不变量 `contracts` 失败 |
| `balance-report.v1` | balance（el-banlance-mg，暂为 `wf.balance`） | 前端 | 写出后；外部实现时写出即校验 | 参考实现：记入清单；外部实现：立即停止 |
| `front-bundle.v1` | front 数据打包（`wf.front.bundle`） | front-mg | 写出后 | 记入清单，不变量 `contracts` 失败 |

fsm-mg 的场景与结果格式由 fsm-mg 自己定义（见该仓库 `docs/`），这里不重复定义；编排器依赖的字段见 `wf/fsm.py` 和 `wf/sections.py`。

## 单位与符号约定

- 功率 MW、无功 MVar、电量 MWh、电流 kA（保护动作值用 A）、电压 p.u.（基准为母线标称电压 `vn_kv`）、时间 min（相对算例起点）。
- 并网点（PCC）功率正为购电、负为送电；储能正为放电、负为充电。与 fsm-mg 一致。

## 版本规则

- 只增加可选字段：向后兼容，版本号不变。
- 删除字段、改字段含义或单位、把可选改为必填：升主版本（例如 `balance-report.v2`），新旧 schema 并存一段时间，`pipeline.json` 里写明各阶段用哪一版。
- 契约文件的 `$id` 与文件名一致，`schema` 字段用 `const` 固定版本名，防止把 v1 的数据当 v2 读。

## 给 el-banlance-mg 和 front-mg 的接入要求

- el-banlance-mg 读 `70-fsm.pass3.result.json`（运行轨迹与账本）和 `60-scenario.feedback.json`（储能等配置），写出 `balance-report.v1`。`checks` 里须包含与 fsm-mg `totals` 的逐项核对，编排器把它作为不变量 `balance_rebinning`。
- front-mg 只读 `front-bundle.v1`，不直接读中间文件。需要新字段时先在这里加可选字段，再在 `wf/front.py` 的 `bundle()` 里填。

## v0.3 新增

| 契约 | 用途 |
|---|---|
| `qsts-report.v1` | 全年逐段潮流汇总（`55-network.qsts.json`） |
| `case.v1` 新增字段 | `scenario.dispatchCase`（由 el-banlance-mg 编译场景）、`topologyWindows`（并网期间的方式窗口）、`qsts` |
| `network-binding.v1` 新增字段 | `elements.pcc[].switches`（多回进线）、`aggregates`（成组电源）、`topology`（方式表）、`islandGridFormingAsPV` |

新增字段都是可选的，原有算例不用改。

## v0.4 新增

| 契约 | 用途 |
|---|---|
| `n1-report.v1` | N-1 叠加结果（`56-network.n1.json`） |
| `remedy-report.v1` | 越限处置闭环结果（`remedy-report.json`） |
| `case.v1` 新增字段 | `n1`（事故类别、筛选方式、自启动系数）、`remedy.measures`（候选措施表） |
| `network-binding.v1` 新增字段 | `topology.transfers`（进线失去后的转供）、`aggregates.*.membersByFsmMode`（某主模式下并列的成员）、`elements.loads[].onElementLoss`、`contingencyResponse.shedOnSourceLoss`、`limits.n1` |

## v0.6 新增

| 契约 | 新增字段 |
|---|---|
| `network-binding.v1` | `topology.autoTransfer`（`close` 候选开关及优先顺序、`isolateIdle`、`reconnectSources`）；`topology.transfers` 改为按事故号（`infeed:`/`line:`/`trafo:`/`tie:`/`source:`）给转入方式或动作 `{close, open}`，旧写法（进线开关号）仍可用；`elements.switches[].ratedKA`；`limits.loadingPct.switch`（缺省 100）；`contingencyResponse.shedOnTransfer` |
| `n1-report.v1` | 事故类别 `tie`；每个结论新增 `transferAction`、`transferSwitches`、`transferActionVaries`、`interruptedLoadMaxMW`、`worstLoadingAtMin`、`branchMaxKA` |
| `network-binding.v1` | `shortCircuit.converterMinK` 允许取 0，表示最小方式不计该源（夜间光伏、可能停运的非黑启动储能）。原约束为大于 0，放宽后旧绑定仍然有效 |
| `network-report.v1` | 只有变流器的断面，`sc[].results.min.relayEstimate`：按拓扑估算的保护安装处电流（`ikssKA`、`sources`、`meshed`），保护灵敏度改用它 |

另外，`55-network.qsts.csv`（逐段表，不在契约内）末尾增加两列：`maxLoadingElement`（该段负载率最高的元件，含开关间隔和电源）和 `maxBranchLoadingPct`（只计线路和主变）。

## v0.7 新增

| 契约 | 新增字段 |
|---|---|
| `network-binding.v1` | `contingencyResponse.shedOnTransfer` 增加对象形式 `{开关号: [负荷组]}`：只在转供合上该开关时联切所列负荷组（备自投按开关联切）。原来的数组形式仍有效，表示任何转供都联切。联切无条件执行，N-1 的失负荷因此是上界 |
| `n1-report.v1` | 每个结论新增 `droppedSources`（事故退出的电源）和 `assumptionFlags`（全部时刻标记的并集）；每条越限新增 `assumptionFlags`（最严重时刻的标记）。目前只有一个标记 `NO_PV_FREQUENCY_RESPONSE`：孤网失去正在充电的可调度电源、且光伏或风电有出力，稳态未计光伏过频降功率，越限是上界 |

两项都只增不改，原有绑定和报告仍然有效。`network-report.v1` 的 N-1 告警（`N1_LIMIT_VIOLATION`）带上界标记时，另有 `upperBound`、`assumptionFlags`、`mitigation` 三个字段；schema 对 findings 条目只约束 `severity`、`code`、`message`，所以不用改 schema。

调度算例 `dispatch-case.v1` 由 el-banlance-mg 定义（见该仓库 `contracts/`）。v0.2 的可选字段：`policy.pcc.importLimit`（`hard` 缺省 / `soft`）、`policy.storage.reserveAtImportCap`、`policy.shed`（`enabled`、`restoreIslandSoc`、`restoreMarginMW`），以及 fsm-mg 配置里的 `config.autoShedPermitted`、`config.pcc`、各负荷组的 `stage` 和 `restoreHoldMin`。

## v0.8 新增

| 契约 | 新增或放宽 |
|---|---|
| `network-binding.v1` | `elements.pcc` 可以为空数组（纯离网方案没有并网点）。schema 原本就没有 `minItems`，这里只是明确用法：此时 `topology.byFsmMode` 只给 I、B，流水线和 N-1 不生成 `infeed:` 事故 |
| `dispatch-case.v1`（el-banlance-mg v0.3） | `policy.shed.restoreWithinStep`（复电可从主步内开始，每主步至多一级）；`policy.shed.reserve`（`protect`、`hours`、`basis` = `peak` / `loadMW` / `forecast`、`loadMW`、`hysteresisSoc`、`shedAtReserve`）：孤网给保护组留储能备用；`fsm.init.projectType = "off_grid"` 时可以不给 `config.pccSwitchId`，并须给 `config.soc.bs`（fsm-mg 要求 soc_min < SOC_bs < soc.shed） |
| `05-dispatch/dispatch.report.json`（不在契约内） | 新增 `derived`（备用点、复电门槛等推导参数）；切负荷动作可带 `reason = "reserve"`，对应 fsm-mg 场景里的 `SHED-RESERVE-<组>-<时刻>` 令牌 |

`network-report.v1` 的 findings 新增提示 `DISPATCH_PROTECTED_RESERVE`（备用参数、到备用点切负荷的次数、保护组与其余负荷的供电率）；findings 条目 schema 不变。

## v0.9 新增

| 契约 | 新增或放宽 |
|---|---|
| `network-binding.v1` | `elements.motors[]` 可给 `element: {"table": "motor", "name": …}`：该异步电动机进 IEC 60909-0 最大方式短路，按 `loadId` 所属负荷组投退（负荷组切除时退出，与 fsm-mg 短路签名同一口径）。绑定校验：`loadId` 须为已定义负荷组；元件所接母线在 `islandBuses` 中；`loading_percent·scaling` 须为 0（功率已含在负荷组里，潮流再计一次会重复）；`pn_mech_mw`、`vn_kv`、`lrc_pu`、`rx`、`cos_phi_n`、`efficiency_n_percent` 须为正。不给 `element` 时同 v0.8，只进 fsm-mg 签名。schema 不变（条目原本只要求 `id`、`loadId`、`modelKey`）。网络里有电动机时，`scModelKey` 计入电动机参数 |
| `network-report.v1` | 短路断面新增 `motors`（断面内供电中的电动机，取自 fsm-mg 短路签名）。`converterEstimate` 在最大方式加上供电中的电动机：I″kM = c·U_n/(√3·Z_M)，与变流器 k·I_r 同相相加，不计电动机到故障点的网络阻抗（上界），新增 `motors[]`（`id`、`loadId`、`ikssKA`、`vnKv`），`method` 注明；最小方式不计电动机。`equipment[]` 新增 `method`：IEC 60909 不适用的断面（`iec60909_not_applicable`）取限流估算参与开断校核（v0.8 不取，只有这类断面的母线为 `unknown`）；IEC 计算失败（`error`）的断面仍不取，估算漏掉外网馈入会偏小 |

两项都只增不改。perunit（`30f8f0c`）和 pandapower 3.5.6 只把外网和同步机当作短路馈入源，网内只有变流器和电动机时都判为无馈入（perunit `NoSource`，pandapower 除零），所以这类断面仍标 `iec60909_not_applicable`，按上面的估算处理。IEC 60909 本身可把电动机阻抗计入戴维南阻抗；要在求解器里按标准算，须改 perunit。

## v0.10 新增

| 契约 | 新增或收紧 |
|---|---|
| `network-binding.v1` | `shortCircuit.equipment[]` 新增可选字段：`peakKA`（额定峰值耐受电流，断路器同时作额定短路关合电流，kA）、`thermalKA`（额定短时耐受电流 I_thr，kA）、`thermalS`（额定短路持续时间 T_kr，s）、`clearingS`（热稳定校核的故障持续时间 T_k = 后备保护动作时间 + 断路器全分闸时间，s）、`clearingBasis`（T_k 的取值依据，文字）。schema 用 `dependentRequired` 要求 `thermalKA`、`thermalS`、`clearingS` 一起给出。收紧：条目原来只要求有 `bus`、`ratingKA`，现在 schema 要求各数值字段为正数，绑定校验另查 `bus` 是网络里的母线。不给新字段时同 v0.9，只做开断校核 |
| `network-report.v1` | `equipment[]` 新增 `peak`（`ratedKA`、`maxIpKA`、`atSignature`、`method`、`marginKA`、`status`）和 `thermal`（`ratedKA`、`ratedS`、`tkS`、`maxIthKA`、`allowedKA`、`jouleKA2s`、`ratedJouleKA2s`、`atSignature`、`method`、`marginKA`、`status`），绑定给出对应额定值时才有。`thermal.allowedKA` 按 IEC 60865-1:2011：T_k ≤ T_kr 时为 I_thr，否则为 I_thr·√(T_kr/T_k)；`status` 按 `maxIthKA ≤ allowedKA` 判。`jouleKA2s`（I_th²·T_k）与 `ratedJouleKA2s`（I_thr²·T_kr）只作对照：T_k > T_kr 时两种判据等价，T_k ≤ T_kr 时按热效应比较（DL/T 5222 的做法）更宽松。最大方式短路断面新增 `ithAtClearing`（按 T_k 分组重算：`tkS`、`status`、`buses{母线: I_th kA}`，失败时带 `error`）。`converterEstimate` 的各母线结果新增 `ipKA` = √2·(Σk·I_r + Σκ_M·I″kM)，并新增 `motorKappa`（最大的 κ_M，用于 m）和 `motors[].kappa` |
| `remedy-report.v1` | 越限对象新增 `kind = sc.peak`、`sc.thermal`（硬约束）；`sc.margin` 同时覆盖开断、峰值、短时三项，峰值和短时的 `key` 带项名（`sc.margin|<母线>|peak`、`sc.margin|<母线>|thermal`），开断的仍是 `sc.margin|<母线>` |

`network-report.v1` 的 findings 新增 `EQUIPMENT_PEAK_EXCEEDED`、`EQUIPMENT_THERMAL_EXCEEDED`（error）和 `EQUIPMENT_PEAK_MARGIN_LOW`、`EQUIPMENT_THERMAL_MARGIN_LOW`（warning，门槛与开断相同：绑定的 `shortCircuit.marginWarnPct`，默认 90%，报告里记为 `equipmentMarginWarnPct`）。

只有 `network-binding.v1` 的 schema 改了；`network-report.v1` 的 `equipment` 条目和 `remedy-report.v1` 的 `residual` 条目原本不约束内部字段，新增字段不用改 schema。i_p 的口径：IEC 断面取求解器结果（perunit：√2·(κ·I_V + I_CS)，电流源部分不乘 κ）；I_th 的 n 取 1。IEC 断面的 I_th 由求解器按 T_k 重算，perunit 与 pandapower 3.5.6 在 κ > 1.99 时令 m = 0（偏小）；估算断面由 workflow 按 IEC 60909-0:2016 的 m 公式计算，κ → 2 取极限 m = 2。

`tools/motor_restart.py` 的输出（电动机自启动静态快照）是工具自己的 JSON，不在契约内，字段见该文件的说明。

## v0.11 新增

| 契约 | 新增 |
|---|---|
| `network-binding.v1` | `shortCircuit.equipmentCoverage`：`all`（缺省）或 `trajectory`。`all` 时设备短路校核取调度轨迹断面与方式包络的最大值；`trajectory` 时只取轨迹断面，同 v0.10 |
| `network-report.v1` | 顶层新增 `modeEnvelope`（object 或 null）：`rule`（计入规则的文字说明）、`combinations`（方式枚举的开关组合总数）、`counted`（计入的组合数）、`modes[]`。`modes[]` 每条有：`mode`（开关位置标签，如 `PCC+ BC35- … BC10+`）、`switches`、`kind`（`grid` 或 `island`）、`violations`（方式枚举给出的不合法项，只会是空或 `DEAD_BUS`）、`declaredAs`（与绑定方式表中同位置的方式名）、`energizedBuses`、`status`（`dead` 为整个组合不带电；其余取求解器状态：`ok`、`iec60909_not_applicable`、`error` 等）；按结果另有 `buses`（同短路断面的母线表）与 `ithAtClearing`，或 `converterEstimate`，或 `error`；开交叉校核时有 `crossCheck`（`engine`、`status`、`maxRelDiffIkss`）。`equipment[]` 新增 `maxFrom`（`sections` 或 `modes`）、`atMode`；给出包络时新增 `coverage`（`sections`：`maxIkssKA`、`atSignature`；`modes`：`maxIkssKA`、`atMode`、`counted`）。`peak`、`thermal` 新增 `atMode`，最大值出自包络时 `atSignature` 为 null |

计入包络的组合：方式枚举中不合法项只有 `DEAD_BUS` 的组合（合法方式、检修方式、N-1 后继方式），按最大方式计算，全部电动机计入；电源只有接在并网母线或构网电源所在连通片上才计入。合环（`LOOP`）、意外成岛、多岛、无构网电源的组合不计。只改元件、不改开关的 N-1 不单独计算。

`network-report.v1` 的 findings 新增 `EQUIPMENT_MODE_ENVELOPE`（info）：最大值出自调度轨迹之外方式的设备及相差最大的一处。包络中计算失败的组合记 `SC_ERROR`（error），与交叉校核引擎相对差超过 1e-6 记 `CROSS_CHECK_MISMATCH`（warning）。

`network-binding.v1` 的 schema 增加 `equipmentCoverage` 枚举；`network-report.v1` 的 schema 增加 `modeEnvelope`，只约束上面列出的必有字段。两项都只增不改，不给 `equipmentCoverage` 时默认计入包络，所以 v0.10 的绑定在 v0.11 下设备结论可能变严（这是本次要修的缺口）。

`tools/motor_accel.py` 的输出（电动机再加速与临界惯量）同样是工具自己的 JSON，不在契约内，字段见该文件的说明。它调用的 `tools/motor_restart.snapshot()` 新增三个可选参数：`motor_pq`（指定电动机的等值功率，代替堵转阻抗）、`which`（只算运行或堵转）、`sweep`（同一网络依次算多组电动机功率，首末点与交叉校核引擎对拍）；不给时调用和输出与 v0.10 相同。

## v0.12 新增

| 契约 | 新增 |
|---|---|
| `network-binding.v1` | `shortCircuit.faultStudy`（可选）：不对称故障的保护复核，求解器 perunit.fault_study（各电源在自身内电势后，变流器按控制与限流，含负序、零序网络、线路与附加对地电容、小电阻和消弧线圈）。字段：`grounding[]`（候选接地点 `id`、`bus`、`kind` = `ngr` 或 `coil`）、`relays[]`（保护安装处 `bus`、区末 `end`、CT 一次 `ctA`、CT 所在 `branch` = `line:<id>:from/to`、`trafo:<id>:hv/lv` 或 `switch:<id>`、`functions` ⊂ V-1、V-2、F-5、C-5、L35-7、F-6、GS-3、GS-4，接地变另有 `ground`）、`busDifferential[]`（`bus` 与接在该母线上的间隔）、`factors`（13 个整定系数）、`samples[]`（参数样本：`c`、`lineTemperature`、`lines` 的零序比值、`loadsMW`、`motors`、全部变流器的 `converters`、各接地点参数 `grounding`、`earthCapacitanceNf`）、`negativeSweep[]`（可选，变流器负序策略的正交扫描：每组 `sources`、`options` ⊂ suppressed、admittance、`required`）、`solverOptions` |
| `network-report.v1` | 短路断面 `sc[]` 新增 `faultStudy`：`status`（`ok`、`skipped`、`error`），`ok` 时有 `online`、`grounds`（投入的接地点）、`relays`（各保护的量取各样本、各故障点的极值，带样本名和故障母线）、`buses`、`earth`（单相接地时各接地点的电容电流、线圈电流、残流范围）、`bySample`（逐样本极值）、`samples`、`faults`、`unsolved`（变流器电流无不动点、不计入极值的故障点）、`errors`、`windows`；给出 `negativeSweep` 时另有 `windowsByNegative` 与 `negativeSweep`（各组合的样本数、无不动点点数、错误）。顶层新增 `protectionAsym[]`：各断面合并的窗口（下限取最大、上限取最小），`status` 为 `ok`、`infeasible` 或 `unknown`，`sections[]` 列出各断面，`byNegative` 为各负序组合的合并窗口（`text`、`meetsRequirement`） |

窗口公式与 tr4 `mgflow/protection.py` 的 `windows_for_mode` 相同（`wf/faults.py` 的 `FORMULAS`）：

| 功能 | 下限 L | 上限 U |
|---|---|---|
| V-1 低电压 | k_sen27 × 区末三相、两相、两相接地故障时保护处最高残压（线电压） | 最低运行电压 / k_rel27 |
| V-2 负序过压 | u2Block（躲正常不平衡） | 区末两相故障保护处负序电压最小 / k_sen47 |
| F-5、C-5、L35-7 零序过流 | k_rel0 × 区外单相接地流过本保护的 3I0 最大 | 末端单相接地 3I0 最小 / k_sen0 |
| F-6、GS-4 零序过压 | 3 × u0Block | 末端（母线）单相接地 3U0 最小 / k_sen59N |
| GS-3 中性点零序过流 | k_relGs3 × 本断面有解的下级零序过流下限的最大值 | 母线单相接地 3I0 最小 / k_senGs3 |
| BUS-1 母线差动 | diffPickupCtFrac × 母线上最大 CT 一次额定 | 母线两相短路电流最小 / k_sen87 |

口径：

- 接地点：每个电气相连片（不经变压器）每种接地方式恰投一处，方式 `modeProfiles.<方式>.groundingPoints` 优先，其次按 `grounding[]` 的顺序。小电阻建模为 YNd 接地变加中性点电阻（零序阻抗 3R + jX0），消弧线圈按所在片的对地电容和脱谐度调谐。
- 不做故障前潮流：各电源内电势取 c 倍空载电压。负荷按额定电压下的功率折成恒导纳进正、负序。
- 变流器电流没有不动点的故障点（例如跟网单元端电压全由自身电流的压降构成、锁相跟着自己转）不计入极值，逐条列在 `unsolved`，findings 记 `FAULT_STUDY_UNSOLVED`（info），与 tr4 的做法相同。
- 有样本或故障类型计算失败（`errors`）时：findings 记 `FAULT_STUDY_ERROR`（error）；窗口“有解”改记 `unknown`（补上失败的样本只会使窗口变窄），“无解”保持。GS-3 的下限取有解的下级，补样本后可能变小，按 `unknown` 处理。
- 负序策略扫描：每个组合把全部样本中该组变流器的负序模型替换为该选项（替换后相同的样本只留一个），重算本断面。组合不满足某组的 `required` 时照算，`meetsRequirement = false`，只用来说明该要求的作用。扫描中有组合计算失败时 findings 记 `FAULT_STUDY_SWEEP_INCOMPLETE`（有满足要求的组合失败时为 warning，否则 info）。
- findings 新增 `PROTECTION_WINDOW_INFEASIBLE`（warning，每个无解窗口一条，给出最紧断面的依据；有满足要求的负序组合能使其有解时注明该组合）。

`network-binding.v1` 的 schema 增加 `shortCircuit.faultStudy`，`network-report.v1` 的 schema 增加 `sc[].faultStudy` 与 `protectionAsym`，都只增不改；不给 `faultStudy` 时报告与 v0.11 相同。

## v0.13 新增

处置方案的复核与闭环（tr4 REPORT v9）。都是可选字段或枚举扩充，不写时报告与 v0.12 相同。

| 契约 | 新增 |
|---|---|
| `network-binding.v1` | `shortCircuit.faultStudy` 增加处置方案用的字段。`relays[].functions` 增加 `I-2`（负序过流）。`relays[].branch` 可写 `switch:<id>`（闭合的母线—母线开关；求解时换成短支路取电流）。`relays[]` 新增 `iLmaxA`（最大负荷电流 A，有 I-2 时必给）、`vtBuses`（另取的 PT 母线，电压判据与安装处 PT 取或）、`directional`（带方向元件的功能，目前只接受 `I-2`）、`activeWithGrounds`（功能 → 接地点 id 表，定值区随接地方式切换）。`grounding[]` 新增 `params`（该接地点的固定参数，覆盖全部样本：`ngr` 为 `rOhm`、`x0Ohm`，`coil` 为 `detuning`、`damping`；给出后样本可不写该接地点）、`withGround`（不参与每片恰投一处的选择，随另一接地点同投同退）。`factors` 增加 `kRel46`、`kSen46`、`i2UnbFrac`、`i2MinCtFrac`（只在有 I-2 时用） |
| `network-report.v1` | `sc[].faultStudy.windows[]`、`windowsByNegative`、`protectionAsym[]`（含 `byNegative`）的 `formula` 增加 `I-2`，`status` 增加 `inactive`。`sc[].faultStudy.relays.<id>` 新增 `part`（零序网络分片号，不经变压器相连的母线同号）；有 I-2 的保护在 `quantities` 里多两个量：`i2EndMinA`（区末两相、两相接地时流过本保护的 I2 最小）、`i2RevMaxA`（区外故障时流过本保护的 I2 最大） |
| `case.v1` | `remedy.plans`：方案 id → `{title, note, measures}`，`measures` 的格式同 `remedy.measures` |
| `remedy-report.v1` | 越限类别新增 `protection.window`。`--plan` 时新增 `plan`、`planTitle`；新增 `fastProtectionTrials`（走保护快速路径的试用次数）。schema 原本不约束这些字段，不用改 |

I-2 的窗口公式（tr4 没有此功能，公式和系数都是 workflow 的假设，须由整定人员确认）：

| 功能 | 下限 L | 上限 U |
|---|---|---|
| I-2 负序过流 | max(k_rel46 × i2UnbFrac × I_L.max，i2MinCtFrac × CT 一次额定，k_rel46 × 区外故障流过本保护的 I2 最大)；带方向时不计第三项 | 区末两相短路（含两相接地）流过本保护的 I2 最小 / k_sen46 |

口径：

- **母联开关上的电流型功能**（I-2、F-5、C-5、L35-7）：perunit 把闭合的母线开关并成一个节点，读不出开关电流。只在有这类保护的断面，把该开关换成 1e5 p.u. 导纳（100 MVA 基准，纯电导，三序相同）的短支路，同 tr4 `mgflow/sc.py` 对母联的处理。其余窗口的变化在 1e-5 量级。
- **`vtBuses`（PT 取或）**：V-1 的残压取各 PT 最低线电压的最小值（任一 PT 低于定值即动作）；V-2 的负序电压、F-6 的 3U0 取各 PT 的最大值。不带电的 PT 不计。GS-4 只用安装处母线。
- **`directional`**：下限不计反方向（区外）故障流过本保护的量。零序过流仍按 tr4 的口径躲区外故障时的本线电容电流，不设方向。
- **`activeWithGrounds`**：投入的接地点不在表中时，该断面的这项功能记 `inactive`（`lo`、`hi` 为 null），不参与各断面合并；各断面都退出时，合并窗口也记 `inactive`。
- **GS-3 下限**只取同一零序网络分片（`part`）内有解的零序过流下限。tr4 取全部；tr4 方案只有 35 kV 小电阻接地，两种取法结果相同。10 kV 也改小电阻接地后必须分片。
- **过渡电阻**：`wf.faults.study_section(..., r_fault_ohm=…, faults=…)` 给各故障相加过渡电阻、只算其中几类故障。这是扫描工具的运行参数，不进绑定，流水线始终按金属性故障计算。

处置闭环（`wf/remedy.py`）：

- **`protection.window` 越限**：合并窗口 `status` 为 `infeasible` 或 `unknown` 时记 hard，键为 `protection.window|<保护>|<功能>`。越限量取 (L − U)/U；`unknown` 记 1。
- **`targets` 前缀匹配**：既可以匹配越限类别，也可以匹配越限键，例如 `protection.window|ESS2|V-2`。这样一个措施可以只针对某个保护的某项功能。
- **`--plan <id>`**：用 `remedy.plans` 中该方案的措施表；不给时用 `remedy.measures`。默认输出目录为 `out/<case>-remedy-<id>`。
- **保护快速路径**：措施的全部修改都在 binding 的 `shortCircuit.faultStudy` 下时，不影响潮流、N-1 和对称短路。这类试用沿用基线的断面状态（流水线新写出的内部文件 `41-network.sc-cases.json`，无契约）和 `50-network.report.json`，只重算不对称故障，其余越限照搬基线。结果写在试用目录的 `run/protection-asym.json`。含其他修改的措施仍跑完整流水线；`--full-pipeline` 可让每次试用都跑完整流水线。
