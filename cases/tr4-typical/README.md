# tr4-typical：典型主接线方案转成 workflow 算例

把 `BMGBMZZZZZ/cases` 仓库 `claude/serene-franklin-cyl51a` 分支 `projects/tr4-typical/`（提交 `db74192`，下称 tr4）的并网方案转成 workflow 算例，跑完整流水线，再与 tr4 自己的 mgflow 结果逐时对拍。测试结论和发现的问题见 [REPORT.md](REPORT.md)。

## 目录

| 文件 | 内容 |
|---|---|
| `build_case.py` | 转换器：调用 tr4 自己的 `mgflow.model.build` / `to_pandapower` 生成网络，补并网点开关、方式开关、短路参数，写出 5 个输入文件和 `provenance.json` |
| `compare.py` | 对拍：先核对入库结果（`results/<方案>/`）、tr4 重跑、workflow 三方的年度指标；入库只有年度汇总，逐时轨迹由 tr4 自己的代码重跑 G01 全年时序潮流（`mgflow.qsts.run_mode`）得到，再与 workflow 逐时、逐母线、逐保护比较 |
| `S1-base/`、`S3-base/`、`S5-base/`、`S7-base/` | 四个并网方案的首年基准场景 |
| `S7-stress/` | S7 压力场景（负荷 ×1.15、老化光伏、两周阴雨），用 `profiles.modifiers` 叠加 |
| `compare/<算例>.md`、`.json` | 各算例的对拍小结与全部指标；tr4 重跑的逐时表 `.tr4-hourly.csv`（每个算例约 2 MB）只作本地缓存，不入库 |

## 转换口径

| tr4 | workflow | 说明 |
|---|---|---|
| `to_pandapower(m, G01, "grid")` | `network.json` | 外网从站端母线移到新母线 `GRID`，经零阻抗母联 `PCC` 接站端母线；`S″k max/min`、`R/X` 取 `grid` |
| 方式开关（`PCC`、`BC35`、`BCH`、`TL*`、`T*`、`BC10`） | `elements.switches` | 线路开关在首端、主变开关在低压侧；接地开关 `GS*` 不进 workflow（只影响零序，workflow 不算） |
| `modes.enumerate_modes` 的 G01 / I01 | `topology.modes` | `byFsmMode`：G → G01，I、B → I01 |
| 光伏、储能按台数均分 | `aggregates.PV` / `aggregates.ESS` | fsm-mg 只有一组 `PV`、一组 `ESS`；储能参考机取第一台黑启动储能 |
| 负荷 F 点、X 点 | 负荷组 `LOAD_F`（不可切）、`LOAD_X`（1 级可切） | 每组两段各 0.5；`onElementLoss: shed`（辐射式单路供电） |
| 能量层并网策略：缺电先放到孤岛备用 SOC、再购电；富余先充、不上网、余量弃光 | `policy.storage.dischargeHours=[[0,24]]`、`chargeHours=[]`、`gridReserveSoc=0.3`、`pcc.maxExportMW=0`、`maxImportMW=import_cap_mw` | tr4 购电达上限时还会动用备用 SOC、再切负荷；el-banlance-mg 只记 `IMPORT_LIMIT_EXCEEDED`。S1 base 有 263 h 不等价，其余方案没有触发 |
| 变流器短路：θ_max 限流倍数取区间上限 | `sgen.k = 1.5`，`converterMinK = 1.1` | 按电流源（`generator_type = current_source`） |
| θ_min 线路电阻 ×1.2 | `line.endtemp_degree = 70` | R(θe) = [1 + 0.004(θe − 20)]·R20 |
| 10 kV 电容器逐时投切、档位逐时继承 | `shunt.step` 静态给定（`--cap-steps`） | S1 全年第 7 h 起两组均投 1 档，取 1；S3、S5 全年 0 档；S7 无电容器 |
| SVG | 不建模 | tr4 潮流也不计 SVG |
| 电动机（每段 2.5 MW） | 不建模 | workflow 的短路不计电动机反馈，见 REPORT |
| 保护：`results/<方案>/07_settings.csv` 中 G01 所在保护区的过流Ⅲ段定值 | `shortCircuit.protection` | 校核点取本线末端母线，`branch` 给出本线，workflow 按本线流过的电流校核；`kSenMin = 1.5`。tr4 判该保护区无解（无推荐值，如 S5 的 TL2）时取躲负荷电流下限 `lo` |

压力场景的老化光伏曲线沿用 tr4 `load_shapes()` 的结果。该函数先把 `pv_pu` 归一化，再用已归一化的最大值（1.0）去除 `pv_aged_pu`，老化曲线因此没有归一化，峰值 1.094 p.u.。转换器保持与 tr4 一致以便对拍，S7-stress 的光伏越限告警由此而来，详见 REPORT。

## 适用范围

只转并网方案（S1、S3、S5、S7）的全年并网（G01）运行。纯离网方案（S2、S4、S6、S8）和并网方案的全年孤网（I01）不在范围内：el-banlance-mg 的调度只能从并网起算，孤网不减载。

## 运行

重新生成算例（需要 tr4 目录；S1 带 `--cap-steps`）：

```bash
python cases/tr4-typical/build_case.py --source <tr4-typical 目录> --scheme S1 --scenario base --cap-steps VC1=1,VC2=1 --out cases/tr4-typical/S1-base
```

```bash
python cases/tr4-typical/build_case.py --source <tr4-typical 目录> --scheme S7 --scenario stress --out cases/tr4-typical/S7-stress
```

跑流水线（每个算例约 2.5 min，产物在 `out/<算例目录名>/`）：

```bash
python -m wf run --case cases/tr4-typical/S1-base
```

对拍（tr4 重跑约 1～2 min，逐时表缓存在 `compare/`，不入库）：

```bash
python cases/tr4-typical/compare.py --source <tr4-typical 目录> --case cases/tr4-typical/S1-base --run out/S1-base --out cases/tr4-typical/compare
```
