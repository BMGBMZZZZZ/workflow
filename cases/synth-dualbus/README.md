# synth-dualbus：双主变分段母线合成网络

> v0.2 新增。全部参数为合成假设（`dataClass: synthetic`），只用于打通工作流和做规模、耗时测试，**不能用于工程结论**。

目前只有网络模型和耗时测试；fsm-mg 场景与绑定文件（`binding.json`）要等 fsm-mg 支持双进线和母联后再补（见 [docs/workflow.md](../../docs/workflow.md) 的 M1）。

## 接线

```
GRID-110 ─┬─ L-110-I ── HV-I ── T1 ──[QF-T1]── MV-I ──┬─ IT 馈线 ×N（电缆 → 10/0.4 kV 变 → 负荷）
          │                                           ├─ T-ESS-I ── ESS-I
          │                                           └─ L-PV ── T-PV ── PV1
          │                                        [QF-TIE]（母联，正常断开）
          └─ L-110-II ─ HV-II ─ T2 ──[QF-T2]── MV-II ─┬─ IT 馈线 ×N
                                                      ├─ T-ESS-II ── ESS-II
                                                      └─ L-DG ── DG-10（DG1、DG2）
```

母线数 = 10 + 4 × N，默认 N = 4（26 条母线）。

## 参数（均为假设）

| 元件 | 取值 | 说明 |
|---|---|---|
| 110 kV 系统 | S″k max 3000 MVA、min 1500 MVA，R/X = 0.1 | 上级系统短路容量 |
| 110 kV 进线 | 243-AL1/39-ST1A，5 km × 2 回 | pandapower 标准线型 |
| 主变 T1、T2 | 50 MVA，110/10.5 kV，uk 10.5%，YNd11，高压侧 ±8 × 1.25% | 分接头取中间档 |
| 10 kV 电缆 | NA2XS2Y 1×240 RM/25 12/20 kV | IT 馈线 0.3 km，光伏 1.0 km，柴发 0.1 km |
| IT 馈线 | 变压器 2.5 MVA、10/0.4 kV、uk 6%；负荷峰值 2.0 MW、cosφ 0.95 | 每段 N 回 |
| 储能 | 每段 5 MW，PCS 5.5 MVA，限流倍数 k = 1.2；升压变 6.3 MVA、uk 7% | 全功率变流器，按电流源 |
| 光伏 | 6 MW，逆变器 6.6 MVA，k = 1.1；升压变 6.3 MVA、uk 7% | 接 I 段 |
| 柴发 | 2 × 2.5 MVA，10.5 kV，x″d = 0.16，R_Gf = 0.07 X″d | 接 II 段，默认停运 |

R_Gf 的取法依据 IEC 60909-0:2016（U_rG > 1 kV 且 S_rG < 100 MVA 时取 0.07 X″d）。

## 运行方式（耗时测试用）

| 方式 | QF-T1 | QF-T2 | QF-TIE | 说明 |
|---|---|---|---|---|
| split | 合 | 合 | 分 | 分列运行 |
| T1-out | 分 | 合 | 合 | T1 停运，T2 带全站 |
| T2-out | 合 | 分 | 合 | T2 停运，T1 带全站 |
| loop | 合 | 合 | 合 | 短时合环 |
| island | 分 | 分 | 合 | 孤网，柴发作平衡节点 |

重建网络文件：

```bash
python cases/synth-dualbus/build_network.py
```
