# tr4-typical：典型主接线方案转成 workflow 算例

> **2026-12-04 暂停归档：** 停在 REPORT v9。没做完的工作、待你决定的问题和需要外部确认的数据见 [TODO.md](TODO.md)。
>
> 【v9】v9（2026-12-04）。本次更新（用户决定：V-2 的两种替代都算；10 kV 接地算“消弧线圈并联中电阻”和“小电阻”两种；扫描过渡电阻；BC10 按 v7 默认值处置）：
> - 新增 `remedy_scan.py`：对纯离网方案五类无解的整定窗口，扫描处置方案的参数。范围包括负序过流 I-2、停用 V-2 并让主变高压侧 V-1 取低压侧 PT、中电阻、小电阻、过渡电阻、S8 母差 CT 上限、S6 TL2 零序过流随接地点投退。结果在 `remedy/`。
> - `build_case.py`：纯离网算例的 `case.json` 写入 `remedy.plans`，含方案 A、B，参数取自 `remedy/summary.json`。绑定的保护点补 `iLmaxA`（取自 tr4 `03_ilmax.csv`）。处置闭环交给 workflow v0.13 的 `wf remedy --plan A|B`。网络和调度文件不变。
> - 新增 `bc10.py`：S3 BC10 的三种处置（复压闭锁、按动态合闸电流整定、缩短 t_d），给出与惯量无关的定值并逐项验证。S1 只给参考量。结果在 `bc10/`。
> 改动处标【v9】。
>
> 【v8】v8（2026-12-03）。本次更新（用户决定 1(a)：改 perunit 加不对称故障，无厂家资料）：
> - 纯离网方案 S2、S4、S6、S8 的 8 个算例重新生成：网络补零序参数（线路 r0、x0、c0 按 tr4 `sequence` 的比值，主变 Yd），绑定新增 `shortCircuit.faultStudy`（接地点、保护点、tr4 第二层 15 个样本、整定系数、变流器负序策略的正交扫描），交给 workflow v0.12 的 `wf/faults.py`（perunit.fault_study）做不对称故障的保护复核；`network.json` 只有线路零序列和主变联结组变化；
> - 并网方案的 9 个算例也按新转换器重新生成：只有 `network.json` 的零序列和 `provenance.json` 的输入摘要变化，没有写 `faultStudy`（并网方案的不对称故障复核排在 (d) 闭环之后，见 REPORT §7.4）；重跑后 `compare/` 与 v7 逐字节相同；
> - 新增 `asym.py`：与 tr4 对拍（workflow 全部电源在线断面 vs tr4 I01 单方式窗口，只读调用 tr4 `sc.scan_mode`、`protection.windows_for_mode`；另对照 `07_settings.csv` 的保护区；消弧线圈电容电流对照 tr4 base 样本），汇总负序策略扫描，并做“跟网闭锁”检查，结果在 `asym/`。
> 改动处标【v8】。
>
> 【v7】v7（2026-12-03）：设备短路校核覆盖全部合法方式和 N-1 后继方式（workflow v0.11 的方式包络）；`compare.py` 新增“方式包络与 tr4 逐方式”表；新增 `accel.py`（备自投合闸后电动机再加速的临界惯量敏感性，结果在 `accel/`）。
>
> v6（2026-12-03）：设备短路耐受补峰值和短时耐受（额定值取 tr4 `schemes/base.json`；T_k 按 tr4 各电压等级相间后备元件的最长动作时间加 0.1 s，逐母线写入 `clearingS`）；新增 S3-stress；新增 `restart.py`（备自投转供后电动机自启动的静态快照，逐元件对照 tr4 定值）。
>
> v5（2026-12-03）：备自投联切按方案静态判断（剩余一台主变带全部 10 kV 负荷超过额定才联切三级负荷；S1、S3 配，S2、S4 不配，BC10 常闭的 S5～S8 不判，结论写入 `provenance.json` 的 `transferCheck`）；短路计入电动机反馈（每段一台等值异步电动机挂在 L1、L2，随所属 F 点负荷组投退，只进最大方式，参数与手算写入 `provenance.json` 的 `motors`）。
>
> v4（2026-12-03）：纯离网方案 S2、S4、S6、S8 可以转换（没有并网点，只有 I01），新增 8 个算例；孤网给一二级负荷（F1、F2）留 4 h 储能备用，复电可从主步内开始（调度宿主 el-banlance-mg v0.3）。
>
> v3（2026-12-03）：负荷按馈线拆组（X1、X2、F1、F2 各成一组，级别错开），备自投合 10 kV 母联时联切三级负荷。
>
> v2（2026-12-02）：调度改用 el-banlance-mg v0.2（购电上限硬约束、动用备用 SOC、分级切负荷），新增全年孤网算例（`--regime island`）和 S1 压力场景，N-1 模拟母联转供与备自投。

把 `BMGBMZZZZZ/cases` 仓库 `claude/serene-franklin-cyl51a` 分支 `projects/tr4-typical/`（提交 `db74192`，下称 tr4）的典型方案（【v4】并网方案和纯离网方案）转成 workflow 算例，跑完整流水线，再与 tr4 自己的 mgflow 结果逐时对拍。测试结论和发现的问题见 [REPORT.md](REPORT.md)。

## 目录

| 文件 | 内容 |
|---|---|
| `build_case.py` | 转换器：调用 tr4 自己的 `mgflow.model.build` / `to_pandapower` 生成网络，补并网点开关、方式开关、短路参数，写出 5 个输入文件和 `provenance.json` |
| `compare.py` | 对拍：先核对入库结果（`results/<方案>/`）、tr4 重跑、workflow 三方的年度指标；入库只有年度汇总，逐时轨迹由 tr4 自己的代码重跑全年时序潮流（`mgflow.qsts.run_mode`；并网算例 G01，孤网与纯离网算例 I01）得到，再与 workflow 逐时、逐母线、逐保护比较 |
| `S1-base/`、`S3-base/`、`S5-base/`、`S7-base/` | 四个并网方案的首年基准场景，全年并网（对应 tr4 `01_energy` 的 `grid/base`） |
| `S7-stress/`、`S1-stress/` | 压力场景（负荷 ×1.15、老化光伏、两周阴雨），用 `profiles.modifiers` 叠加。S1-stress 购电达上限后要动用备用 SOC 并切负荷 |
| 【v6】`S3-stress/` | S3 压力场景（修正同上，电容器档位同 S1），用于 N-1 转供和电动机自启动快照 |
| `S7-island-base/`、`S7-island-stress/` | S7 全年孤网（从孤网起算，对应 `island/base`、`island/stress`；网络方式 I01） |
| 【v4】`S2-*/`、`S4-*/`、`S6-*/`、`S8-*/`（各 base、stress） | 纯离网方案（对应 tr4 `01_energy` 的 `island/base`、`island/stress`；网络方式 I01）。S2：35 kV，100 MW 光伏 + 100 MW/400 MWh；S4、S6：35 kV，50 MW + 50 MW/200 MWh（高、低负荷连续性）；S8：10 kV，20 MW + 20 MW/80 MWh |
| `compare/<算例>.md`、`.json` | 各算例的对拍小结与全部指标；tr4 重跑的逐时表 `.tr4-hourly.csv`（每个算例约 2 MB）只作本地缓存，不入库。【v6】增加 i_p 和设备短路耐受表（与 tr4 `06_equipment_check.csv` 对照）。【v7】设备表取轨迹断面与方式包络的最大值并注明出处；新增方式包络与 tr4 逐方式的对照表 |
| 【v6】`restart.py` | 电动机自启动快照的批量驱动：按 tr4 `02_modes.csv` 找 T1 失去、合 BC10 后的方式（S1 G09、S3 G31、S2 I09、S4 I31），调用 `tools/motor_restart.py` 算 M1、M1+M2 两种组合，逐元件对照 tr4 `07_settings.csv` 的定值（复压的低电压元件按 tr4 推荐值和惯例 0.7 U_n 各判一次） |
| 【v6】`restart/` | `summary.json`、`summary.md`（两种电势取不利者的包络表、逐算例表、逐元件表）和 `snapshots/` 下 24 个快照（`<算例>-<组合>.json` 为事故前电势或纯离网，`-setpoint.json` 为设定值电势） |
| 【v7】`accel.py` | 电动机再加速的批量驱动：转供后方式与保护元件同 `restart.py`；对 M1、M1+M2，按惯量 H（0.05～20 s，S_rM 基准）、无压时间 t_d（0.3～1.1 s）、平方转矩与恒转矩负载、两种外网电势扫描，给出每个元件的误动惯量区间和最长启动持续时间；单因素敏感性：启动转矩 0.6、1.0，额定转差 0.8%，负载率 0.8，VC1 投回。电动机除铭牌外的参数是假设 |
| 【v7】`accel/` | `summary.json`（全部结果、两种电势的包络、电动机拟合）和 `summary.md`（主表、负载率 0.8、各敏感性、M1+M2、加速时间、电动机拟合、未整定元件） |
| 【v8】`asym.py` | 纯离网方案不对称故障保护复核的对拍：读 `out/<算例>/50-network.report.json` 的 `protectionAsym` 与各断面 `faultStudy`；tr4 侧只读调用 `mgflow/sc.py` 的 `scan_mode`（I01，第二层全部样本）和 `mgflow/protection.py` 的 `windows_for_mode` 得到 I01 单方式窗口（按方案缓存为 `asym/tr4-<方案>-I01.json`），并读 `results/<方案>/07_settings.csv` 中含 I01 的保护区；消弧线圈（小电阻）所在片的电容电流对照 tr4 base 样本的 `ground_info`；base 算例另做跟网闭锁检查（把全部样本的跟网单元改为闭锁再算一遍，与原样本取并集，看剔除无不动点的故障点是否改变结论） |
| 【v8】`asym/` | `summary.json`（逐算例、逐保护功能的窗口与三方对照、负序扫描计数（`negativeSweep` 合并各断面，`negativeSweepFull` 全在线断面）、接地电流、跟网闭锁检查）和 `summary.md`（一致性、结论计数、跟网闭锁检查、负序扫描（合并各断面与全在线断面两张表）、接地电流、S2/S4/S6/S8 逐项表） |
| 【v9】`remedy_scan.py` | 纯离网方案保护整定无解项的处置方案扫描。断面取 workflow 产物 `out/<算例>/41-network.sc-cases.json` 中的全部短路断面，窗口按断面合并（与 `protectionAsym` 同口径）。扫描内容：V-2 换负序过流 I-2（无方向、带方向）；停用 V-2，主变高压侧 V-1 并取低压侧 PT；10 kV 消弧线圈并联中电阻（按电阻电流 I_R 扫描，求各 F-5、C-5 有解的最小 I_R）；10 kV 小电阻接地（中性点电流 200～1000 A）；单相接地过渡电阻（0 与 1 Ω～10 kΩ，三种接地各算一次，求各零序窗口的翻转电阻）；S8 母差下限给出的 BC10 CT 上限；S6 TL2 零序过流按接地点投退。默认只算四个 base 算例（stress 的故障样本与 base 相同） |
| 【v9】`remedy/` | `summary.json`（`design`：中电阻、小电阻的设计参数；`cases`：逐算例的各项扫描结果）和 `summary.md`（结论表、逐项表、手算核对）；`loop.json`、`loop.md`（`remedy_loop.py` 的闭环汇总） |
| 【v9】`remedy_loop.py` | 汇总 `wf remedy --plan A`、`--plan B` 的产物：逐算例、逐方案的保护窗口越限（基线 → 处置后）与其余 hard 越限分开计，采纳、否决、跳过的措施，处置后状态有变化或原先无解的窗口。处置后的窗口取最后一个被采纳措施的试用目录下 `run/protection-asym.json`，没有采纳时取基线 |
| 【v9】`bc10.py` | S3 备自投转供后 BC10 的处置：取转差扫描的极值（堵转）整定，结果与惯量 H、t_d、负载类型无关。(a) 复压闭锁的低电压定值上限；(b) 按动态合闸电流的电流定值下限，并核对 tr4 保护区上限和合于 L1 故障的灵敏度；(c) 现定值在 t_d 0.1～1.1 s 下的误动区间。M1 参与（低电压保护 9 s）与不参与（0.5 s）两种都算。每个定值都用 `tools/motor_accel.py` 在 H 0.05～20 s、两种负载、两种外网电势、全部 t_d 上复核 |
| 【v9】`bc10/` | `summary.json`、`summary.md`（各处置的定值、验证结果、M1 不参与时的稳态电流、手算核对） |

## 转换口径

| tr4 | workflow | 说明 |
|---|---|---|
| `to_pandapower(m, G01, "grid")` | `network.json` | 外网从站端母线移到新母线 `GRID`，经零阻抗母联 `PCC` 接站端母线；`S″k max/min`、`R/X` 取 `grid` |
| 【v4】纯离网方案：`to_pandapower(m, I01, "island")`，`grid_connected` 为假 | `network.json` 没有 `GRID`、`PCC` 和外网；`elements.pcc = []`；`topology.modes` 只有 I01，`byFsmMode`：I、B → I01；`referenceVoltagePu = vref_island_pu` | tr4 孤网把 V/f 参考（`GFM_REF`）作为 ext_grid 挂在站端母线，转换器去掉它，workflow 按储能参考源建参考（与 S7 全年孤网相同，见 REPORT §3.5 的参考源口径差） |
| 方式开关（`PCC`、`BC35`、`BCH`、`TL*`、`T*`、`BC10`） | `elements.switches` | 线路开关在首端、主变开关在低压侧；接地开关 `GS*` 不进 workflow（只影响零序，workflow 不算）。母联、进线开关额定电流 1.25 kA（tr4 `mgflow/qsts.py` 的间隔额定 1250 A），写入网络 `switch.in_ka` |
| N-1 后继方式规则（`mgflow/modes.py` 的 `n1_table`）：合一台母联或线路开关，空充元件退出 | `topology.autoTransfer`：`close` 按 BC35、TL1、TL2、BCH、BC10 的顺序（方案里有的），`isolateIdle`、`reconnectSources` 为真 | 自动搜索在 G01 上逐位复现 tr4 的全部后继方式（`tests/test_transfer.py`）；tr4 只判拓扑能否供电，workflow 另算转供后的潮流 |
| 【v3】主变 N-1 的规划判据：GB 50059-2011 断开一台主变时，其余主变（含过负荷能力）满足全部一、二级负荷（条款号未核对） | `contingencyResponse.shedOnTransfer = {"BC10": ["LOAD_X1", "LOAD_X2"]}` | 合上两侧都是 10 kV 负荷母线的母联（BC10）转供时，联切两段三级负荷；35 kV 侧转供（BCH、BC35）不联切。联切无条件执行，失负荷是上界。【v5】只在需要的方案上配（下一行） |
| 【v5】tr4 没有对应项（用户决定 1(a)：转换器静态判断） | `transfer_check`：S_peak = max_t \|Σ(P + jQ)\|（全部 10 kV 负荷，各按自己的 cosφ 计无功，base、stress 取大者），与 `limits.loading_max_pct`（100%）× S_rT（剩余主变，两侧取小）比较 | S1、S3：178.2%（stress）> 100%，配联切，联切后 96.8%；S2、S4：71.3% ≤ 100%，不配（绑定没有 `contingencyResponse`）；S5～S8 的 BC10 在 G01/I01 合位，不经备自投合闸，不判。不计电容器补偿和主变损耗（偏保守）；设计配置不随场景变，所以两个场景取同一结论 |
| `modes.enumerate_modes` 的 G01 / I01 | `topology.modes` | `byFsmMode`：G → G01，I、B → I01（【v4】纯离网方案只有 I01） |
| 光伏、储能按台数均分 | `aggregates.PV` / `aggregates.ESS` | fsm-mg 只有一组 `PV`、一组 `ESS`；储能参考机取第一台黑启动储能 |
| 负荷 F 点（二级及以上）、X 点（三级）；切负荷先切 X、再切 F | 【v3】每个负荷点一组：`LOAD_X1` 1 级、`LOAD_X2` 2 级、`LOAD_F1` 和 `LOAD_F2` 3 级；`autoShedPermitted` 为真 | fsm-mg 只有 1–3 级加"不切"，所以 F1、F2 同级，同时切、同时恢复。每组接一条母线，`onElementLoss: shed`（辐射式单路供电）。tr4 只切缺额（连续），fsm-mg 一次切掉一级的整组，缺供电量因此大于等于 tr4。v2 是 `LOAD_X`、`LOAD_F` 两组，各占两段 0.5 |
| 复电：tr4 没有延时 | 每组 `restoreHoldMin = 10`、`restMs = 300 000`（5 min）；【v4】孤网 `policy.shed.restoreWithinStep = true` | 恢复条件保持 10 min 后启动 5 min 计时、再合闸；取值为假设。【v4】复电计划可从主步内任一时刻起算（孤网充电时 SOC 到下一级的复电门槛即开始），但 fsm-mg 每主步至多提交一次普通复电、切过负荷的主步不复电（规则表 L02），所以仍是每小时至多恢复一级 |
| 能量层并网策略：缺电先放到孤岛备用 SOC、再购电；购电达上限时动用备用 SOC（放到 soc_min），仍不够切负荷；富余先充、不上网、余量弃光 | `policy.storage.dischargeHours=[[0,24]]`、`chargeHours=[]`、`gridReserveSoc=0.3`、`pcc.maxExportMW=0`、`maxImportMW=import_cap_mw`；`pcc.importLimit = "hard"`，fsm-mg 的 `config.pcc` 按同一上限自查 | v0.1 时 el-banlance-mg 只记 `IMPORT_LIMIT_EXCEEDED`，S1 base 有 263 h 不等价；v0.2 动用备用 SOC 后与 tr4 逐时一致 |
| 能量层孤网策略（`regime = "island"`）：放电到 soc_min 后切负荷；不投柴发 | `--regime island`：`initialMode = "I"`，储能作参考源，PCC 分位；`soc.shed = soc_min + 0.01 = 0.11` | fsm-mg 要求 soc.shed 严格高于放电下限。v3：SOC 降到 0.11 时 fsm-mg 自动切最低一级（X1），到 0.1 时 el-banlance-mg 逐级加切 X2、F1 + F2。【v4】加了下一行的备用后，F1、F2 在 0.11 由 fsm-mg 自动切除，SOC 不再降到 0.1 |
| 【v4】tr4 没有对应项（用户决定：门槛按留够一二级负荷 4 h） | `policy.shed.reserve = {"protect": ["LOAD_F1", "LOAD_F2"], "hours": 4, "basis": "peak"}` | 备用点 E_res = E(soc.shed) + 4 h × P_F,peak / η_dis，P_F,peak 为全年 F1 + F2 需求之和的峰值（含压力场景修正）。孤网放电到备用点时切三级负荷（先 X1、再 X2），F1、F2 一直供到 soc.shed；三级负荷要 SOC ≥ 备用点 + 0.01 才复电。S7 base 的备用点 SOC 0.3205，S8 base 0.1942 |
| 【v4】纯离网方案：tr4 没有黑启动预留 | `init.projectType = "off_grid"`；不给 `pccSwitchId`，`config.switches = []`；`soc.bs = soc_min + 0.005 = 0.105` | fsm-mg 要求 off_grid 项目设黑启动预留 SOC_bs（soc_min < SOC_bs < soc.shed，否则报"黑启动预留阈值无效"），取值为假设。在孤网中 SOC 降到 SOC_bs 时 fsm-mg 按受控停机转 D；本例 F 在 soc.shed（0.11）已切除，SOC 不会降到 0.105 |
| 变流器短路：θ_max 限流倍数取区间上限；θ_min 光伏不在线、储能只有黑启动机组在线（`mgflow/sc.py` 的 `pv_on`、`ess_units`） | `sgen.k = 1.5`；`converterMinK`：黑启动储能 1.1（PCS 限流倍数区间下限），其余储能和光伏 0 | 按电流源（`generator_type = current_source`）。只有变流器的孤网断面用限流估算，最小方式各母线 0.605 kA（S7），与 tr4 相同。v1 时全部取 1.1，孤网最小值被高估 4 倍 |
| θ_min 线路电阻 ×1.2 | `line.endtemp_degree = 70` | R(θe) = [1 + 0.004(θe − 20)]·R20 |
| 10 kV 电容器逐时投切、档位逐时继承 | `shunt.step` 静态给定（`--cap-steps`） | S1 全年第 7 h 起两组均投 1 档，取 1；【v6】S3-stress 同 S1；S3-base、S5 全年 0 档；S7 无电容器 |
| 【v6】设备额定值：tr4 `schemes/base.json` 的 `breaker_ka`、`thermal_s`、`peak_ka` | `shortCircuit.equipment[]`：`ratingKA` = `thermalKA` = 31.5，`thermalS` = 3，`peakKA` = 80 | 短时耐受电流取开断电流（断路器惯例）。80 kA 是常见铭牌值，按 IEC 62271-1 的 2.5 倍为 78.75 kA，不影响结论 |
| 【v6】tr4 没有对应项（用户决定 2(a)：T_k 取后备保护加断路器全分闸） | `clearingS` = 该电压等级相间故障后备元件的最长动作时间（tr4 `07_settings.csv`，各方式取最大；纯离网方案为电压型后备）+ `--t-break`（默认 0.1 s，假设）；主变高压侧过流同时计入低压侧电压等级 | S1、S3、S5：35 kV 2.2 s、10 kV 1.6 s；S7：10 kV 1.6 s；S2、S4、S6：35 kV 1.9 s、10 kV 1.6 s；S8：10 kV 1.3 s。电容器、SVG、接地变的过流不计（不清除母线故障）。DL/T 5222 对电器取后备保护时间加断路器开断时间（版本、条款号未核对） |
| SVG | 不建模 | tr4 潮流也不计 SVG |
| 电动机：每段一台等值异步电动机挂在 10 kV 负荷母线，计入 F 点负荷内，只用于短路和自启动（`mgflow/sc.py` θ_max、θ_base 计入，θ_min 不计） | 【v5】`motor` 元件 M1、M2（L1、L2），`pn_mech_mw` = `load.motor_mw_per_section`（并网方案 2.5、纯离网方案 1.0），`lrc_pu` 6、`rx` 0.1、cosφ 0.82、η 91%，`vn_kv` 10.5，`loading_percent` 0；绑定 `elements.motors` 的 `loadId` 为该段 F 点（LOAD_F1、LOAD_F2） | 只进最大方式短路，F 点切除时退出。手算 I″kM = 1.1 × 10.5 / (√3 × Z_M)：2.5 MW 1.216 kA，1.0 MW 0.486 kA。U_rM 取母线标称 10.5 kV（同 tr4）；铭牌若为 10 kV，反馈约大 10%。S7、S8 的电动机额定（2.5、1.0 MW）大于所在段 F 点峰值负荷（2.0、0.8 MW），tr4 数据本身如此，照取（短路偏大，对开断偏保守），`provenance.json` 的 `motors[].exceedsFPeak` 标出 |
| 保护：`results/<方案>/07_settings.csv` 中 G01 所在保护区的过流Ⅲ段定值 | `shortCircuit.protection` | 校核点取本线末端母线，`branch` 给出本线，workflow 按本线流过的电流校核；`kSenMin = 1.5`。tr4 判该保护区无解（无推荐值，如 S5 的 TL2）时取躲负荷电流下限 `lo` |
| 【v4】纯离网方案的保护：tr4 按纵联电流差动 + 电压型后备（低电压、负序过压）+ 零序配置，没有线路过流Ⅲ段 | `shortCircuit.protection` 为空；【v8】不对称故障的保护复核见下面几行 | 【v8】workflow v0.12 复核 V-1、V-2、F-5、C-5、L35-7、F-6、GS-3、GS-4、BUS-1（窗口公式同 tr4 `windows_for_mode`）；纵联差动的主保护（F-7、C-6、L35-1）仍以 tr4 为准 |
| 【v8】`sequence.line_r0_over_r1`、`line_x0_over_x1`、`line_c0_over_c1`（区间取 `value`） | 线路 `r0_ohm_per_km`、`x0_ohm_per_km`、`c0_nf_per_km` = 正序值 × 比值 | 只是网络里的基准值；故障计算按样本的比值重设（`samples[].lines`）。tr4 只在序网里用零序，不进潮流，所以潮流结果不变 |
| 【v8】`transformer.hv_neutral_grounded`（false） | 主变 `vector_group` = Yd（true 时 YNd），`vk0_percent` = `vk_percent`、`vkr0_percent` = `vkr_percent` | 同 tr4 SeqNet：主变零序不通，35 kV 与 10 kV 是各自的零序片 |
| 【v8】接地：`m.grounds`（35 kV 小电阻 `ngr35`，10 kV 消弧线圈 `coil10`）；`c_extra_10kv_nf` | `faultStudy.grounding`（`ngr`、`coil`）；样本给 `rOhm`、`x0Ohm`（接地变零序电抗）或 `detuning`、`damping`；`earthCapacitanceNf` 给 10 kV 主母线（L 母线）附加电容 | workflow 把小电阻建成 YNd 接地变加中性点电阻（零序 3R + jX0），接在 0.4 kV 哑母线上；消弧线圈按所在片对地电容调谐（tr4：Y0 += b0·(d − j(1 − v))）。每个电气相连片每种接地方式恰投一处（tr4 `modes.py` R4、R5）。`r_temp` 1.2 对应 `lineTemperature = min`（IEC 60909 的 70 °C 端温） |
| 【v8】变流器：tr4 `sc.SeqNet` 第二层（非线性） | `samples[].converters`：光伏跟网（`limit` = k_pv，`gain` = k_q，`threshold` = v_lvrt，`active` 1.0），储能构网（`impedance` = j·x_v，`limit` = k_pcs）；负序按样本的 `neg`、`neg_pcs`：导纳（光伏 y2_pu 实数，储能 −j/x_v）或抑制，负序电流上限为限流值的 0.5 倍 | 15 个样本（base、max、min 及其逐个翻转）逐项照搬 `theta_samples`；负荷按 `load_mw_per_section × 份额 × load_frac`，有电动机时 F 点减去电动机功率；不在运的变流器写 null。与 tr4 SeqNet 逐样本对拍：三序电压最大差 S8 1.0×10⁻⁵、S2 1.9×10⁻⁵ p.u.（tr4 收敛容差 1×10⁻⁵） |
| 【v8】保护点：`sc.relay_points` | `faultStudy.relays`：CT 支路 `line:<id>:from/to`、`trafo:<id>:hv/lv`、`switch:<母联>`；功能按 `cls`：线路类 V-1、V-2（`diff_voltage` 时）加零序过流（35 kV 联络线 L35-7、集电线 C-5、10 kV 馈线 F-5），10 kV 馈线再加 F-6；主变 V-1、V-2；接地变 GS-3（小电阻）或 GS-4（消弧线圈）。`busDifferential`：S、H、L、F 母线及接在其上的间隔 | 系数取 tr4 `schemes/base.json` 的 `protection`，F-6、GS-4 的 1.5 与 GS-3 的 1.1、2 是 tr4 代码内常数 |
| 【v8】`pv_inverter.neg_seq`、`pcs.neg_seq`（`options`、`required`） | `faultStudy.negativeSweep`：光伏、储能各一组，选项取 `options`，`required` 照写（纯离网方案：储能 PCS 负序导纳为必需，光伏缺省抑制、可选导纳） | 无厂家资料时给出各组合下的窗口；不满足 `required` 的组合照算并标出 |
| 【v9】`results/<方案>/03_ilmax.csv` | `faultStudy.relays[].iLmaxA` | 负序过流 I-2 的正常不平衡下限 = `i2UnbFrac`（0.1，假设）× I_L.max。I-2 的系数（`kRel46` 取零序过流的 1.5，`kSen46` 取负序过压的 1.5，`i2MinCtFrac` 0.1）写在 `factors.basisI2`，均为假设 |
| 【v9】tr4 没有对应项（整定无解项的处置） | `case.json` 的 `remedy.plans`：方案 A、B（`build_case.remedy_plans`，参数取 `remedy/summary.json`） | 两个方案共用：主变高压侧 V-1 并取低压侧 PT（`LVPT-*`）；同一母线有两条 35 kV 联络线零序过流且本侧有小电阻接地点时，随接地点投退（`GATE-*`）；母差无解时把 CT 改到允许的最大标准变比（`CT-*`，一次设备）。A：V-2 逐个换带方向的 I-2（`I2-*`），I-2 无解处退回停用 V-2（`NOV2-*`）；10 kV 消弧线圈并联中电阻（`COIL-R`，一次设备）。B：逐个停用 V-2（`NOV2-*`）；10 kV 改小电阻接地（`LOW-R`，一次设备，接地变保护由 GS-4 改为 GS-3）。措施全部只改 `shortCircuit.faultStudy`，闭环走保护快速路径 |

压力场景的老化光伏曲线沿用 tr4 `load_shapes()` 的结果。该函数先把 `pv_pu` 归一化，再用已归一化的最大值（1.0）去除 `pv_aged_pu`，老化曲线因此没有归一化，峰值 1.094 p.u.。转换器保持与 tr4 一致以便对拍，S7-stress 的光伏越限告警由此而来，详见 REPORT。

## 适用范围

转并网方案（S1、S3、S5、S7）的全年并网（G01）或全年孤网（I01，`--regime island`），【v4】以及纯离网方案（S2、S4、S6、S8）的全年孤网（I01，缺省即 `island`，给 `--regime grid` 报错）。不含柴发（tr4 `base.json` 的 `diesel.enabled` 为假）。失网窗口（并网中途失网、再并网）不在 tr4 的能量层里，这里也不加。

【v3】负荷拆组只处理 tr4 的两段镜像模板：每个负荷点接在 F 或 X 母线上，X 点按段号占 1、2 级（3 级留给一二级负荷），所以只能有两段。不满足时转换器报错退出。

## 运行

重新生成算例（需要 tr4 目录；S1 带 `--cap-steps`；全年孤网加 `--regime island`；负荷拆组、BC10 联切、【v4】孤网备用和纯离网的 off_grid 配置由转换器自动生成）：

```bash
python cases/tr4-typical/build_case.py --source <tr4-typical 目录> --scheme S1 --scenario base --cap-steps VC1=1,VC2=1 --out cases/tr4-typical/S1-base
```

```bash
python cases/tr4-typical/build_case.py --source <tr4-typical 目录> --scheme S7 --scenario stress --out cases/tr4-typical/S7-stress
```

```bash
python cases/tr4-typical/build_case.py --source <tr4-typical 目录> --scheme S7 --scenario base --regime island --out cases/tr4-typical/S7-island-base
```

【v4】纯离网方案（不用给 `--regime`；tr4 I01 全年潮流中 S2、S4、S6 的电容器和分接头全年都在 0 档，S8 没有电容器，所以都不带 `--cap-steps`）：

```bash
python cases/tr4-typical/build_case.py --source <tr4-typical 目录> --scheme S8 --scenario base --out cases/tr4-typical/S8-base
```

跑流水线（每个算例约 2～2.5 min；【v4】纯离网约 1.5～3 min）：

```bash
python -m wf run --case cases/tr4-typical/S1-base --out out/S1-base
```

【v6】S3-stress 与 T_k（`--t-break` 改保护固有动作时间与断路器全分闸时间之和，默认 0.1 s）：

```bash
python cases/tr4-typical/build_case.py --source <tr4-typical 目录> --scheme S3 --scenario stress --cap-steps VC1=1,VC2=1 --out cases/tr4-typical/S3-stress
```

对拍（tr4 重跑约 1～2 min，逐时表缓存在 `compare/`，不入库）：

```bash
python cases/tr4-typical/compare.py --source <tr4-typical 目录> --case cases/tr4-typical/S1-base --run out/S1-base --out cases/tr4-typical/compare
```

【v6】电动机自启动快照（批量，S1～S4 的 base、stress）：

```bash
python cases/tr4-typical/restart.py --source <tr4-typical 目录> --out cases/tr4-typical/restart
```

单个快照（默认外网等值电势取事故前求得值，`--source-emf setpoint` 取设定值）：

```bash
python tools/motor_restart.py --case cases/tr4-typical/S3-stress --open TL1,T1 --close BC10 --restart M1 --cap-out VC1
```

【v7】电动机再加速与临界惯量（批量约 4 min；`--markdown-only` 只按已有的 summary.json 重写 summary.md）：

```bash
python cases/tr4-typical/accel.py --source <tr4-typical 目录> --out cases/tr4-typical/accel
```

单个算例（`--element` 可重复；`--load-a 1` 为恒转矩负载）：

```bash
python tools/motor_accel.py --case cases/tr4-typical/S3-base --open TL1,T1 --close BC10 --restart M1 --cap-out VC1 --element "BC10 充电/过流;switch:BC10;687;0.9"
```

【v8】纯离网方案的不对称故障保护复核与 tr4 对拍（先按上面的命令重新生成并跑完 8 个纯离网算例；tr4 单方式窗口每个方案 2～5 s，按方案缓存；8 个算例连同跟网闭锁检查，有缓存时约 15 s）：

```bash
python cases/tr4-typical/asym.py --source <tr4-typical 目录> --runs out --out cases/tr4-typical/asym
```

【v9】处置方案扫描。先用 v0.13 跑完四个纯离网 base 算例（扫描读 `out/<算例>/41-network.sc-cases.json`）；全部扫描约 25 min，过渡电阻部分占一半以上：

```bash
python cases/tr4-typical/remedy_scan.py --runs out --out cases/tr4-typical/remedy
```

然后重新生成 8 个纯离网算例（`remedy.plans` 读 `remedy/summary.json`），按方案跑处置闭环（默认输出到 `out/<算例>-remedy-<方案>`）：

```bash
python -m wf remedy --case cases/tr4-typical/S8-base --plan A
```

【v9】汇总 8 个算例 × 2 个方案的闭环结果（读 `out/<算例>-remedy-<方案>/`）：

```bash
python cases/tr4-typical/remedy_loop.py --runs out --out cases/tr4-typical/remedy
```

【v9】BC10 处置（S3 的 base、stress；加上 S1 只给参考量）：

```bash
python cases/tr4-typical/bc10.py --source <tr4-typical 目录> --cases S3-base,S3-stress,S1-base,S1-stress --out cases/tr4-typical/bc10
```
