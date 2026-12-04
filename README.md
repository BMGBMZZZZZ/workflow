# workflow：微电网四仓库串联工作流

> 版本 v0.1（初版，以下内容均为本次新增）

**结论**：四个仓库已经按“编排仓库 + 固定提交号 + JSON 契约”串成一条可复算的流水线（pipeline）。演示算例跑通了 24 h 的完整闭环（失网 → 储能桥接 → 柴发带载 → 再并网）：fsm-mg 三遍回放的运行轨迹逐项一致；潮流和短路由 perunit 计算，与 pandapower 对拍，电压差约 1e-15 p.u.，Ik″ 相对差不超过 1.3e-14；电量平衡与 fsm-mg 的能量账本闭合。全流程约 3 s。el-banlance-mg 和 front-mg 目前是空仓库，这两个阶段先由本仓库的参考实现顶上，它们的输入输出契约（JSON Schema）已经定好。

> v0.4 更新：新增 N-1 叠加（`wf/contingency.py`，给出事故后越限和整定用负荷电流基础值）和越限处置闭环（`wf/remedy.py`，`python -m wf remedy`，按“控制 → 运行方式 → 一次设备”试用措施表，含不可行出口）。v0.3 的全年算例 [cases/synth-dualbus](cases/synth-dualbus/README.md)、调度宿主接入、拓扑映射、方式枚举和全年逐段潮流不变。目标工作流、实施计划和各阶段结果见 [docs/workflow.md](docs/workflow.md)。

> v0.5 更新：用 tr4 典型方案（[cases/tr4-typical](cases/tr4-typical/README.md)，S1/S3/S5/S7 并网方案）做跑通测试，测试报告见 [REPORT](cases/tr4-typical/REPORT.md)。据此修了四处：保护灵敏度改按保护所在支路流过的电流（绑定新增可选字段 `shortCircuit.protection[].branch`；不给时仍按母线总电流，校核点有其它馈入时会高估）；孤网下判合环；调度宿主的购电越限、孤网缺电标志转成告警；全年逐段潮流与 N-1 的越限进入 findings 和运行摘要。

> **v0.13 更新（本次）**：
> - **保护整定无解项进入处置闭环**（`wf/remedy.py`）：不对称故障的合并窗口无解或未知时，记 hard 越限 `protection.window|<保护>|<功能>`。措施的 `targets` 可按越限键前缀匹配，只针对某个保护的某项功能。`case.json` 新增 `remedy.plans`（多个处置方案），用 `python -m wf remedy --case <算例> --plan <方案>` 选用，默认输出到 `out/<算例>-remedy-<方案>`。
>   - **保护快速路径：** 措施只改 `shortCircuit.faultStudy` 时，试用沿用基线的断面状态（流水线新写的内部文件 `41-network.sc-cases.json`）和基线报告，只重算不对称故障，每次约 10 s；其余越限照搬基线。`--full-pipeline` 让每次试用都跑完整流水线。
> - **`wf/faults.py` 新增处置用的功能和口径**（契约只增不改，见 [contracts/README](contracts/README.md) 的 v0.13）：
>   - 负序过流 I-2，可带方向。tr4 没有这一功能，窗口公式和系数是本仓库的假设；
>   - 另取 PT（`vtBuses`，与安装处 PT 取或）；
>   - 功能随接地点投退（`activeWithGrounds`，退出时状态记 `inactive`）；
>   - 接地点的固定参数和随动接地点（`params`、`withGround`），用于消弧线圈并联电阻、小电阻接地；
>   - 母联开关上的电流型功能：开关换成短支路取电流；
>   - GS-3 的下限只取同一零序网络分片；
>   - 过渡电阻扫描接口 `study_section(..., r_fault_ohm=…)`，只给扫描脚本用，不进绑定。
> - **tr4 纯离网方案**（`cases/tr4-typical/`）：
>   - `remedy_scan.py` 扫描 V-2 的两种替代、10 kV 的两种接地方式和各零序窗口的翻转电阻；
>   - 转换器把方案 A（负序过流 + 消弧线圈并联中电阻）、B（停用 V-2 + 小电阻接地）写进 8 个算例的 `remedy.plans`，`remedy_loop.py` 汇总闭环结果；
>   - `bc10.py` 给出 S3 BC10 再加速误动的与惯量无关的处置。
>   - 测试报告更新为 [REPORT v9](cases/tr4-typical/REPORT.md)。
>
> **v0.12 更新**：
> - **不对称故障的保护复核**（`wf/faults.py`，求解器 perunit.fault_study，固定到 my-project `92367d9`）：绑定给出 `shortCircuit.faultStudy` 时，对每个短路断面、每个参数样本、每类故障（三相、两相、两相接地、单相接地）在全部带电母线上各设一次故障，求保护安装处的负序电压、零序电压、最低线电压和零序电流，按 tr4 `mgflow/protection.py` 的公式给出 V-1 低电压、V-2 负序过压、F-5/C-5/L35-7 零序过流、F-6/GS-4 零序过压、GS-3 中性点零序过流、BUS-1 母线差动的整定窗口 [L, U]。
>   - 模型：各电源在自身内电势后（不做故障前潮流）；构网变流器为虚拟阻抗后电势、限流后保持相角削幅，跟网变流器按端电压注入无功电流并保留有功；负序为“抑制”或“负序导纳（电流上限为限流值的一定份额，正序让出裕度）”；零序含线路 r0、x0、c0，主变联结组，小电阻（YNd 接地变 + 中性点电阻）和消弧线圈（按所在片对地电容调谐），母线附加对地电容；负荷折成恒导纳。
>   - 接地点按“每个电气相连片每种接地方式恰投一处”在每个断面自动选取，方式的 `groundingPoints` 优先。
>   - **变流器负序策略的正交扫描**（`faultStudy.negativeSweep`）：没有厂家资料时，把光伏、储能各组的负序模型分别换成各选项，全部组合各算一遍，给出各组合下的窗口；不满足方案采购要求的组合照算并标出。
>   - 网络报告：短路断面新增 `faultStudy`（各保护的量及出处、接地电流、逐样本极值、无不动点的故障点、窗口），顶层新增 `protectionAsym`（各断面合并：下限取最大、上限取最小；`byNegative` 为各负序组合）。findings 新增 `PROTECTION_WINDOW_INFEASIBLE`、`FAULT_STUDY_UNSOLVED`、`FAULT_STUDY_ERROR`、`FAULT_STUDY_SWEEP_INCOMPLETE`。前端新增不对称故障复核表。
>   - 口径：变流器电流没有不动点的故障点（跟网单元锁相无不动点）同 tr4 剔除并逐条列出；有样本计算失败时，“有解”的窗口改记未知。
> - tr4 纯离网方案（S2、S4、S6、S8）：workflow 全部电源在线断面的窗口与 tr4 I01 单方式窗口逐项一致（`cases/tr4-typical/asym.py`），消弧线圈电容电流与 tr4 相同。负序过压在“储能 PCS 负序导纳”（方案的采购要求）下无解，与光伏负序策略无关；10 kV 消弧线圈系统的馈线零序过流各组合下都无解。测试报告更新为 [REPORT v8](cases/tr4-typical/REPORT.md)。
>
> **v0.11 更新**：
> - **设备短路校核覆盖全部合法方式和 N-1 后继方式（方式包络）**：原先只校调度轨迹出现过的拓扑，漏掉非正常联络、检修和 N-1 后继方式（v0.10 的已知缺口）。现在设备校核另按方式枚举的每个开关组合各算一次最大方式短路，与轨迹断面取大。
>   - 计入的组合：不合法项只有 `DEAD_BUS`（部分母线不带电）的组合，即合法方式、检修方式和 N-1 后继方式。合环、意外成岛、多岛、无构网电源的组合不计。电源只有接在并网母线或构网电源所在连通片上才计入；电动机全部计入。
>   - 只有变流器和电动机的孤网组合用限流估算（上界）。IEC 组合在开了交叉校核时与 pandapower 逐个对拍。
>   - 只改元件、不改开关的 N-1（例如线路退出）不单独算：一般使短路电流减小，但变流器电流重新分配时没有严格证明。
>   - 网络报告新增 `modeEnvelope`：`rule`、`combinations`、`counted` 和逐组合结果 `modes[]`。每条有 `mode`、`switches`、`kind`、`violations`、`energizedBuses`、`status`，以及 `buses`、`ithAtClearing` 或 `converterEstimate`、`crossCheck`。
>   - 设备项新增 `maxFrom`（`sections` 或 `modes`，相等时取 `sections`）和 `atMode`；`coverage` 分列轨迹断面与方式包络各自的最大值和出处。`peak`、`thermal` 同样给出 `atSignature` 或 `atMode`。
>   - findings 新增提示 `EQUIPMENT_MODE_ENVELOPE`，列出最大值出自轨迹之外方式的设备。包络中计算失败的组合记 `SC_ERROR`，对拍超差记 `CROSS_CHECK_MISMATCH`。
>   - 绑定 `shortCircuit.equipmentCoverage = "trajectory"` 可退回 v0.10 的做法。前端设备表的最大 I″k 注明出自哪个方式。
> - tr4 算例：S1、S3 的 10 kV 最大 I″k 由 18.33、10.06 kA 变为 23.50、13.92 kA。tr4 全部方式为 23.47、13.90 kA（G03、G05），相差 +0.14%、+0.13%，v0.10 的缺口闭合。并网方式与 tr4 逐方式对拍的相对差不超过 0.22%，孤网估算偏大 2%～11%（上界）。
> - **电动机再加速与临界惯量**（`tools/motor_accel.py`，Python 准稳态）：在 v0.10 的静态快照上补时间维，回答"备自投合闸后电动机再加速，保护会不会误跳"。
>   - 电动机：由铭牌（P_rM、η_r、cosφ_r、I_LR/I_rM、U_rM）加假设的 s_n、T_LR/T_r、T_max/T_r 拟合双笼等值电路。额定点和堵转点的硬约束逐项复现；T_max 达不到目标时取可行范围内最接近的值，并标出。
>   - 网络：沿转差取约 62 点，每点把电动机换成等值导纳算一次潮流（首末点与 pandapower 对拍），得到端电压和各测点电流随转差的表。一张表覆盖全部惯量。
>   - 机械：失电期间按负载转矩惰行（平方转矩、恒转矩有解析解）；合闸后解 2H·dω/dt = T_e·u² − T_L，时间由 t = 2H∫dω/f(ω) 的累积表查得。
>   - 判据：合闸电流超过定值即启动（复压元件另要电压低于定值）；返回系数过流 0.95、低电压 1.05；启动持续 ≥ t_s 记误动。输出每个元件、每个无压时间的误动惯量区间（对数 80 点加二分细化）和最长启动持续时间，另给加速时间和等效堵转时间。
>   - 边界：准稳态，不含电磁暂态和合闸冲击；失电期间不计残压与反馈；不计电动机自身的低电压保护。不能代替用实际数据的动态仿真。
>   - `tools/motor_restart.py` 的 `snapshot()` 新增可选参数 `motor_pq`、`which`、`sweep`，原调用和输出不变。
> - tr4 算例（`accel.py`，结果在 `accel/`）：S3 转供后 BC10 充电/过流会不会误跳，取决于负载类型和无压时间 t_d。恒转矩负载在 t_d 0.8～1.1 s、H 低于约 1.9～4.8 s（S_rM 基准）时误跳；平方转矩负载用典型参数不误跳，但 t_d 1.1 s 时最长启动持续 0.81～0.85 s，离 0.9 s 只差 0.05～0.09 s。测试报告更新为 [REPORT v7](cases/tr4-typical/REPORT.md)。
>
> **v0.10 更新**：
> - **设备短路耐受补峰值和短时耐受**：绑定 `shortCircuit.equipment[]` 新增可选的 `peakKA`（额定峰值耐受电流）、`thermalKA` 与 `thermalS`（额定短时耐受电流及其持续时间）、`clearingS`（短路持续时间 T_k，取后备保护动作时间加断路器全分闸时间）和 `clearingBasis`（T_k 的依据）；`thermalKA`、`thermalS`、`clearingS` 须一起给出。网络报告的设备项增加 `peak`、`thermal` 两项结论；findings 增加 `EQUIPMENT_PEAK_EXCEEDED`、`EQUIPMENT_PEAK_MARGIN_LOW`、`EQUIPMENT_THERMAL_EXCEEDED`、`EQUIPMENT_THERMAL_MARGIN_LOW`；处置闭环增加 `sc.peak`、`sc.thermal` 两类越限，`sc.margin` 同时覆盖开断、峰值、短时三项。
>   - i_p：IEC 60909 断面取求解器结果 √2·(κ·I_V + I_CS)（perunit 口径，电流源部分不乘 κ）；只有变流器和电动机的孤网断面取 √2·(Σk·I_r + Σκ_M·I″kM)，与 I″k 估算一样是上界。
>   - I_th = I″k·√(m + n)：IEC 断面按各母线的 T_k 分组重算最大方式（`ithAtClearing`）；估算断面的 m 按 IEC 60909-0:2016 的公式随 κ、T_k 计算（κ → 2 取极限 m = 2）；n 取 1。允许值按 IEC 60865-1:2011：T_k ≤ T_kr 时为 I_thr，否则为 I_thr·√(T_kr/T_k)；另给出 I_th²·T_k 和 I_thr²·T_kr 作对照。
> - **电动机自启动静态快照**（`tools/motor_restart.py`）：备自投转供后，失电段电动机按堵转阻抗重新接入，与自启动成功后的稳态各算一次潮流，给出电动机端电压、最低母线电压、主变负载率和转供开关电流。并网时外网串入系统阻抗 Z_Q；Z_Q 后的等值电势默认在事故前方式里求出并保持（`--source-emf pre-event`），也可直接取设定值（`setpoint`，偏严，作敏感性）。孤网比较电源视在功率与构网电源的限流能力 Σk·S_r。只给启动瞬间的静态结果，不能代替动态仿真。
> - tr4 算例：T_k 按 tr4 定值表各电压等级相间后备保护的最长动作时间加 0.1 s（`--t-break`）；设备额定值按 31.5 kA / 3 s 短时耐受、80 kA 峰值耐受（峰值是假设）；新增 S3-stress；批量快照 `restart.py` 按 tr4 方式表找转供后方式，逐元件对照 tr4 定值，两种等值电势取不利者。测试报告更新为 [REPORT v6](cases/tr4-typical/REPORT.md)。
> - **已知缺口**：设备耐受只校核调度轨迹上出现过的拓扑，不是全部合法方式。tr4 S1、S3 的 10 kV L1 段因此比 tr4 全部方式的最大 I″k 小 22%、28%，方向不安全；本例余量足够，结论不变。【v0.11 已补：方式包络】
>
> **v0.9 更新**：
> - **短路计入异步电动机反馈**：绑定 `elements.motors[]` 给出网络里的 `motor` 元件后，电动机进 IEC 60909-0 最大方式短路，随所属负荷组投退（负荷组切除时退出，与 fsm-mg 短路签名一致）；最小方式不计。电动机的功率已含在负荷组里，元件须 `loading_percent = 0`，绑定校验会拦下。
> - **只有变流器和电动机的孤网断面**：perunit 与 pandapower 都不把电动机当作馈入源，IEC 60909 仍判为不适用；限流估算在最大方式加上电动机的 c·U_n/(√3·Z_M)（同相相加，上界），并参与设备开断校核（原先这类断面的开断结论为 unknown）。IEC 计算失败的断面不取估算。
> - tr4 算例：转换器按剩余主变容量静态判断是否配备自投联切（S1、S3 配，S2、S4 不配，母联常闭的 S5～S8 不判），每段一台等值电动机挂在 10 kV 负荷母线；测试报告更新为 [REPORT v5](cases/tr4-typical/REPORT.md)。
>
> **v0.8 更新**：
> - **调度宿主升到 el-banlance-mg v0.3**（`8ced632`）：
>   - 孤网可给一二级负荷留储能备用（`policy.shed.reserve`）：备用点 = soc.shed 的电量 + 保护组 h 小时的放电电量（按峰值、给定功率或未来 h 小时的预测积分）。放电到备用点先按级切非保护组，非保护组要 SOC 回到备用点 + 回差以上才复电；
>   - 复电可从主步内开始（`policy.shed.restoreWithinStep`），仍受 fsm-mg 每主步至多一次普通复电的约束；
>   - 纯离网项目（`projectType = off_grid`）可以不给并网点开关。
> - **纯离网网络**：`elements.pcc` 可以为空，流水线、N-1、对拍不需要改代码；纯离网方案要在调度里设 fsm-mg 的黑启动预留 `soc.bs`。
> - 备用的参数和效果进入 findings（`DISPATCH_PROTECTED_RESERVE`，提示级）。
> - tr4 新增纯离网方案 S2、S4、S6、S8 的 8 个算例，孤网算例改为留 4 h 一二级负荷备用；测试报告更新为 [REPORT v4](cases/tr4-typical/REPORT.md)。
>
> **v0.7 更新**：
> - **备自投按开关联切**：`contingencyResponse.shedOnTransfer` 可写成 `{开关号: [负荷组]}`，只在转供合上该开关时联切（原数组形式表示任何转供都联切）。联切无条件执行，N-1 的失负荷是上界。
> - **孤网电源 N-1 的上界标记**：N-1 结果新增 `droppedSources`、`assumptionFlags`。孤网失去正在充电的储能、且光伏有出力时，稳态未计光伏过频降功率，越限标 `NO_PV_FREQUENCY_RESPONSE`；对应告警注明上界，并给出措施（储能跳闸联切光伏或快速限发，或按 N-1 配置储能容量）。失去的储能在放电时不标，那时的过载是真实的。
> - tr4 算例的负荷按馈线拆组（X1、X2、F1、F2，级别错开），合 10 kV 母联转供时联切三级负荷（GB 50059 一、二级负荷判据），测试报告更新为 [REPORT v3](cases/tr4-typical/REPORT.md)。
>
> **v0.6 更新**：
> - **N-1 母联转供与备自投**：绑定新增 `topology.autoTransfer`（按优先顺序试合母联、分段、备用进线，取第一台能恢复全部失电负荷母线且不合环的开关，随后断开空充的串联元件）和按事故号声明的 `topology.transfers`；母联误跳（`tie:`）进入事故集；母联、进线开关按 `ratedKA` / `in_ka` 校核负载率；`contingencyResponse.shedOnTransfer` 为备自投联切。转供后另一台主变是否过载、转供期间短时失电的负荷（`interruptedLoadMaxMW`）都给出。
> - **调度宿主升到 el-banlance-mg v0.2**：可从孤网起算；购电上限为硬约束，先动用孤岛备用 SOC，再按 fsm-mg 负荷级别整组切负荷；孤网按 SOC_shed 和放电下限分级切负荷，条件恢复后复电。切负荷、动用备用 SOC 进入 findings（`DISPATCH_LOAD_SHED`、`DISPATCH_RESERVE_USED`），调度与账本的核对增加实际供电、缺供和分组供电。
> - **修正**：N-1 里同组光伏、风电成员退出后，其余成员不再按份额多发（原先孤网会报出 200% 的虚假电源过载）。全年逐段潮流的逐段表增加 `maxLoadingElement` 和只计线路、主变的 `maxBranchLoadingPct`。
> - **修正（孤网保护灵敏度）**：只有变流器的孤网断面，过流保护灵敏度原先用故障母线的限流估算总电流（全部在线变流器 k·I_r 相加）且不折算两相，结论偏不安全。现按拓扑取保护安装处流过的电流（保护背后的电源不计），两相按 √3/2 折算；`converterMinK` 可取 0，表示最小方式不计该源。
> - tr4 算例增加 S1 压力场景和 S7 全年孤网（base、stress），测试报告更新为 [REPORT v2](cases/tr4-typical/REPORT.md)。

演示数据全部是合成的（`dataClass: synthetic`），只用于打通流程和暴露失效模式，**不能用于工程结论**。

## 架构

```mermaid
flowchart LR
  SRC["场景 scenario（fsm-mg examples/ems-day.json）<br/>网络 network.json + 绑定 binding.json"]
  subgraph FSM["fsm-mg（Node ≥ 22）"]
    P1["fsm.pass1<br/>不带网络描述回放"]
    P2["fsm.pass2<br/>带网络描述回放 → modeIndex"]
    P3["fsm.pass3<br/>带潮流回传回放 → networkCompliance"]
  end
  subgraph WF["workflow（本仓库适配层 wf/）"]
    BIND["network.bind<br/>签发网络描述（变化才注入）"]
    FB["network.feedback<br/>powerFlowResult 回传"]
  end
  subgraph PU["my-project（perunit，Rust + PyO3）"]
    SOLVE["network.solve<br/>代表点潮流 + IEC 60909 短路<br/>pandapower 对拍"]
  end
  BAL["balance<br/>el-banlance-mg（暂为 wf.balance）<br/>balance-report.v1"]
  FRONT["front<br/>front-mg（暂为 wf.front）<br/>front-bundle.v1"]
  OUT[["90-front.index.html<br/>run-manifest.json"]]
  SRC --> P1 --> BIND --> P2 --> SOLVE --> FB --> P3 --> BAL --> FRONT --> OUT
  SOLVE -- "network-report.v1" --> FRONT
```

为什么回放三遍：fsm-mg V1.8 要求由工程适配层签发网络描述（`network`），才会按方式建 `modeIndex` 断面索引；而签发描述又要先知道每个时刻的开关实位和在线电源。所以第一遍先拿运行轨迹，第二遍带描述拿断面，第三遍把潮流结果回传给 fsm-mg 做网络校核。三遍轨迹必须一致，否则说明注入改变了状态机行为（这一点作为不变量检查）。

## 四个仓库的分工

| 仓库 | 固定提交 | 在流水线中的作用 | 本仓库里的接口 |
|---|---|---|---|
| [fsm-mg](https://github.com/BMGBMZZZZZ/fsm-mg) | `ec11035` | 单岛状态机 TR4 V1.8：事件回放、能量账本、断面索引、网络校核回传 | `wf/fsm.py`（调用 `node bin/fsm-mg.cjs`） |
| [my-project](https://github.com/BMGBMZZZZZ/my-project) | `30f8f0c` | perunit：交流潮流与 IEC 60909-0:2016 三相短路，直接读 pandapower 网络 | `wf/solve.py` |
| [el-banlance-mg](https://github.com/BMGBMZZZZZ/el-banlance-mg) | `8ced632` | 闭环调度宿主（v0.3）：把源荷曲线和失网窗口编译成 fsm-mg 全年场景（算例用 `scenario.dispatchCase` 引用）；可从孤网起算，购电上限硬约束、动用备用 SOC、分级切负荷与复电；孤网一二级负荷储能备用、主步内复电 | 契约 `contracts/balance-report.v1`，参考实现 `wf/balance.py` |
| [front-mg](https://github.com/BMGBMZZZZZ/front-mg) | `4cf74a9` | 前端展示（仓库目前只有 README） | 契约 `contracts/front-bundle.v1`，参考实现 `wf/front.py` |

完整提交号、阶段定义和外部命令模板见 [`pipeline.json`](pipeline.json)。

## 快速开始

需要 git、Python 3.13、Node ≥ 22。用 perunit 求解还需要 Rust（由 my-project 的 `rust-toolchain.toml` 锁定为 1.97.0）。

1. 安装依赖并检出四个仓库（检出到 `./repos/`，切到 pipeline.json 固定的提交）：

```bash
python -m pip install -r requirements.txt
```

```bash
python -m wf fetch
```

2. 构建并安装 perunit（没有 Rust 可跳过，见第 4 步的替代命令）：

```bash
(cd repos/my-project && rustup toolchain install)
```

```bash
(cd repos/my-project/python && maturin build --release --locked --out ../../../dist)
```

```bash
python -m pip install --no-deps dist/perunit-*.whl
```

3. 运行测试和演示算例：

```bash
python -m pytest -q
```

```bash
python -m wf run --case cases/demo-ems-day --strict-pins
```

4. 没有 Rust 时只用 pandapower 求解（不做对拍）：

```bash
python -m wf run --case cases/demo-ems-day --engine pandapower --no-cross-check
```

5. 运行全年算例（约 1.5 min）并查看运行方式枚举：

```bash
python -m wf run --case cases/synth-dualbus
```

```bash
python -m wf modes --case cases/synth-dualbus
```

6. 运行越限处置闭环（约 16 min，每项措施重跑一次流水线；结论为不可行时退出码为 3）：

```bash
python -m wf remedy --case cases/synth-dualbus
```

7. 实测全年时序潮流耗时（约 10 分钟；加 `--hours 300` 可快速试跑）：

```bash
python tools/bench_qsts.py
```

结果在 `out/demo-ems-day/`，浏览器打开 `90-front.index.html` 即可查看（单文件，无外部依赖）。

其他命令：`python -m wf repos` 查看各仓库实际检出的提交与固定值是否一致；`python -m wf fetch --ref fsm-mg=main` 临时改用别的分支联调（此时不要加 `--strict-pins`）。

退出码：`0` 正常；`1` 输入文件（`case.json`、`binding.json`）不合契约、必需仓库缺失、提交号不符（`--strict-pins`）或外部阶段失败；`3` 不变量不成立（回传后运行轨迹变了、平衡与账本不闭合、阶段产物不合契约）。工程发现（灵敏度不足、IEC 60909 不适用等）**不会**让命令失败，它们写在报告和页面里。

## 产物

| 文件 | 阶段 | 内容 |
|---|---|---|
| `10-scenario.source.json` | prepare | 去掉原有网络描述后的源场景 |
| `20-fsm.pass1.*.json` | fsm.pass1 | 第一遍回放的输入与结果 |
| `05-dispatch/` | prepare | 仅当场景由调度宿主编译：fsm-mg 场景、分段表、调度报告 |
| `32-network.modes.json` | prepare | 仅当绑定有方式表：全部开关组合的合法性判定 |
| `55-network.qsts.json`、`55-network.qsts.csv` | network.qsts | 仅当算例启用：全年逐段潮流的越限时数、网损、分方式支路最大电流（`qsts-report.v1`）与逐段表 |
| `56-network.n1.json` | network.n1 | 仅当算例启用：各（方式 × 事故）的结论、事故后越限、整定用负荷电流基础值（`n1-report.v1`） |
| `30-scenario.bound.json`、`31-network.bind-log.json` | network.bind | 注入网络描述后的场景；注入记录、告警、带电母线自洽检查 |
| `40-fsm.pass2.*.json` | fsm.pass2 | 带 `modeIndex` 的回放结果 |
| `50-network.report.json` | network.solve | 代表点潮流、各断面短路（max/min）、设备短路耐受校核（开断、峰值、短时）、保护灵敏度、【v0.12】不对称故障的保护复核（`sc[].faultStudy`、`protectionAsym`）、对拍、工程发现（`network-report.v1`） |
| `60-scenario.feedback.json` | network.feedback | 带 `powerFlowResult` 回传帧的场景 |
| `70-fsm.pass3.*.json` | fsm.pass3 | 闭环回放结果（含 `networkCompliance`） |
| `80-balance.report.json`、`80-balance.hourly.csv` | balance | 逐时电量、KPI、与 fsm-mg 总量的核对（`balance-report.v1`） |
| `90-front.bundle.json`、`90-front.index.html` | front | 前端数据包（`front-bundle.v1`）与参考页面 |
| `run-manifest.json` | — | 各仓库提交号、输入文件 SHA-256、工具版本、阶段耗时、不变量与契约校验结果 |

## 怎么保证结果可信

| 检查 | 方法 | 位置 |
|---|---|---|
| 运行轨迹不受注入影响 | pass1 与 pass2、pass1 与 pass3 逐项比较状态、转换（时刻、规则）、电量总计、各方式时长 | `run-manifest.json` → `invariants` |
| 电量平衡与账本闭合 | 逐时重分箱后的各项电量与 fsm-mg `totals` 比较，容差 1e-6 MWh | 同上 |
| 交接物格式 | 网络报告、平衡报告、前端数据包按 `contracts/*.schema.json`（JSON Schema 2020-12）校验 | 同上 → `contracts` |
| 求解器正确性 | perunit 与 pandapower 逐断面对拍；LOAD-10 三相短路手算验算（见算例 README） | `tests/test_sc_handcalc.py` |
| 模型可追溯 | 模型键是内容哈希：改参数会改键，断面签名随之变化 | `tests/test_adapters.py` |
| 网络文件与参数表一致 | `build_network.py` 重建的网络须与提交的 `network.json` 完全一致 | 同上 |
| 外部阶段挂钩 | 用临时 pipeline.json 把平衡、前端换成外部脚本；外部输出违反契约时立即停止 | `tests/test_external_stages.py` |
| 上游版本固定 | CI 默认 `--strict-pins`，实际检出与固定提交不一致即失败 | `.github/workflows/pipeline.yml` |

## 演示算例暴露的工程问题

这些都是合成参数下的结果，用来说明流水线能抓到哪类问题。

| 发现 | 数值 | 含义 |
|---|---|---|
| IEC 60909 不适用 | 只有储能 PCS 带孤网的断面（约 0.13 h） | 全功率变流器按电流源处理，网内没有电压源，等效电压源法不成立。这里给的是限流估算（k·I_r 同相叠加），不是标准方法，须用厂家故障电流特性或 EMT 校核 |
| 孤网故障水平骤降 | MAIN-10：并网 Ik″max 9.113 kA，仅 PCS 孤网约 0.104 kA，约 88 倍 | 按并网方式整定的过流保护在孤网可能拒动 |
| 保护灵敏度不足 | F-LOAD-OC（动作值 200 A）最低灵敏系数 0.41（仅 PCS 孤网，限流估算按两相 √3/2 折算），门槛 1.5 | 需要孤网整定组、方向/电压闭锁或差动等方案 |
| 开断裕度偏低 | ESS-04 Ik″max 45.35 kA，达 50 kA 额定的 90.7% | 上级短路容量增大或扩容并机后可能越限 |
| 账本不含网损 | 平衡源有功比 fsm-mg 账本多 7～18 kW | fsm-mg 的 `lossMW` 不含网络损耗，平衡与网络两侧口径不同 |

## 边界条件与已知限制

- **只算三相对称工况**：潮流是平衡三相；短路只算三相（两相按 Ik2 ≈ √3/2·Ik3 近似）。单相接地、不对称故障、零序网络和接地方式的影响都没有算。【v0.12】绑定给出 `shortCircuit.faultStudy` 时另做不对称故障的保护复核（perunit.fault_study），见下一条。
- 【v0.12】**不对称故障的保护复核是准稳态相量计算**：变流器按控制与限流的稳态特性（不含锁相、电流环的暂态和闭锁时序），不做故障前潮流；参数只取区间端点（逐个翻转），不是概率分布；变流器电流没有不动点的故障点被剔除（tr4 同口径，剔除的点数与 tr4 的不收敛点数相同；本例把全部样本的跟网单元改为闭锁补算并取并集，窗口下限变化不超过 0.4%，上限不变，结论不变）。负序策略、负序导纳和限流份额没有厂家资料时只能给范围；正式整定要用厂家模型或 EMT 核实。
- **变流器短路**：IEC 60909-0:2016 只把全功率变流器当作电流源（k·I_r）；构网型（grid-forming）PCS 的故障电流取决于控制和限流策略，标准方法覆盖不到。孤网保护结论必须用厂家数据复核。
- **回传给 fsm-mg 的仍是代表点潮流**：每个断面只回传 `representativePoints` 选出的几个时刻。算例启用 `qsts` 后另算全年逐段潮流，但结果目前只出报告，不回写调度。
- **设备短路耐受只覆盖调度轨迹上的拓扑**：各断面取调度全年实际出现过的开关状态，检修方式和全年没用到的其他合法方式不校核，最大值可能偏小（tr4 S1、S3 的 L1 段比全部方式的最大值小 22%、28%，最大值出现在 tr4 的 G03、G05：10 kV 两段经 BC10 合在一起，由两台主变同时供给）。用于设备选型时须另按全部合法方式和 N-1 后继方式校核。
- **短时耐受的口径**：n 取 1（交流分量不衰减），电动机反馈的衰减不计，偏保守；变流器在 T_k 内是否一直输出限流电流（还是提前闭锁、脱网）未计。T_k 只计一次故障，重合闸和连续故障的热累积不计。IEC 断面的 I_th 取求解器结果，perunit 与 pandapower 在 κ > 1.99（R/X < 0.0034）时令 m = 0，偏小。峰值耐受与关合能力按同一 i_p 校核，没有区分额定短路关合电流。
- **电动机自启动只有静态快照**：堵转阻抗给出的是启动电流上界，不给加速时间、热累积，也不给低电压保护、接触器释放的时间配合；孤网参考源按理想电压源，只比较限流能力。结果离门槛越近，越要做动态仿真。
- **N-1 只算事故后稳态**：转供只算动作后的开关位置和潮流，不含备自投的动作时间、闭锁逻辑（母线故障时应闭锁）、电压和频率暂态、N-1-1。默认只算筛选出的时刻，换网络后应用 `"sample": "all"` 核对一次。
- **整定用负荷电流只是基础值**：正常与 N-1 取大后乘统一的自启动系数（算例取 2.0，是假设）。电流来自逐时均值，不含小时内峰值。
- **处置闭环不生成措施**：措施表由人给出，程序按固定顺序试用和取舍，不比较经济性，不保证组合最少。`out/<算例>-remedy/remedy-report.json` 是处置结果，`final-case/` 是采纳措施后的算例。
- 【v0.13】**保护窗口的处置只在准稳态模型里校核**：负序过流的公式与系数、负序方向元件的可靠性（极化电压低、方向角随电源组合变化）、中电阻的投切逻辑与热容量、多变比 CT 低抽头的准确限值都没有建模，要由整定人员和厂家确认。处置闭环只处理措施针对的越限，其余越限（例如 N-1 过载）原样保留，所以 `status` 可能仍是 `INFEASIBLE`。
- **单岛**：fsm-mg 是单岛状态机，绑定文件只描述一个岛。多回进线和母联由适配层按方式表映射，但两段母线分别孤网（多岛）不在范围内。
- **限值来源**：电压限值按 GB/T 12325-2008（20 kV 及以下三相 ±7%）。该标准约束的是供电点，用到岛内各母线是偏保守的简化。地区未定，其他标准体系的取值见 [docs/design.md](docs/design.md)。
- **调度是规则式的**：el-banlance-mg v0.3 按固定规则调度（不是优化），切负荷只能按 fsm-mg 的负荷级别整组切（1～3 级），缺额小于组负荷时切掉的电量多于缺额；每主步至多恢复一级（fsm-mg 规则）。一二级负荷备用守住了供电优先级，代价是更多弃光（见 tr4 REPORT v4）。电量核算阶段仍由 `wf.balance` 参考实现承担；front-mg 未实现。

## 接入 el-banlance-mg / front-mg 的真实实现

在 `pipeline.json` 对应阶段的 `external` 里填命令模板即可，不用改编排代码：

- 平衡阶段可用占位符：`{repo}`（仓库检出目录）、`{in}`（`70-fsm.pass3.result.json`）、`{scenario}`（`60-scenario.feedback.json`）、`{out}`（须写出符合 `balance-report.v1` 的 `80-balance.report.json`）。输出不合契约时流水线立即停止。
- 前端阶段可用占位符：`{repo}`、`{in}`（`90-front.bundle.json`）、`{out}`（输出目录）、`{network}`、`{balance}`。

契约说明见 [contracts/README.md](contracts/README.md)。

## 升级上游提交

1. `python -m wf fetch --ref <仓库>=<新提交或分支>`，然后 `python -m pytest -q` 和 `python -m wf run --case cases/demo-ems-day`。
2. 结果符合预期后，把新提交号写进 `pipeline.json` 的 `ref`，单独提交一次。CI 会用 `--strict-pins` 复核。

也可以在 GitHub Actions 里手动触发 `pipeline`，在输入框里填某个仓库的提交或分支。

## 目录

```
pipeline.json            四个仓库的固定提交与阶段定义
wf/                      编排与适配层（Python）
contracts/               各阶段交接物的 JSON Schema
cases/demo-ems-day/      演示算例：合成 10 kV 网络、绑定文件、算例配置
tests/                   手算验算、适配层单元测试、端到端与外部挂钩测试
docs/design.md           设计说明：问题定义、方案比较、难点、验证、待确认问题
docs/workflow.md         目标工作流（七步）、实测数据与实施计划
cases/synth-dualbus/     全年算例：双主变分段母线合成网络、调度输入、绑定
cases/tr4-typical/       tr4 典型方案转成的全年算例、转换器、对拍脚本与测试报告
tools/bench_qsts.py      全年时序潮流耗时测试
tools/motor_restart.py   电动机自启动静态快照（备自投转供后，运行与堵转两次潮流）
tools/motor_accel.py     电动机再加速与临界惯量（双笼电动机、沿转差扫描潮流、机械方程，Python 准稳态）
wf/faults.py             【v0.12】不对称故障的保护复核（perunit.fault_study、整定窗口、负序策略扫描）
.github/workflows/       CI：检出四仓库 → 构建 perunit → 测试 → 演示算例 → 上传产物
```
