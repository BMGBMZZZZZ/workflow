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
