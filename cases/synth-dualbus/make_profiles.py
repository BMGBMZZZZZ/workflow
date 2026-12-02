"""生成 synth-dualbus 的合成全年逐时源荷曲线 profiles.csv（MW）。固定随机种子，可原样重建。

负荷：IT 负荷合计峰值 16 MW（8 回 × 2 MW），负荷率 0.70～0.95 日波动；必保与可切各占一半。
光伏：晴空正弦日曲线 × 季节系数 × 逐日云量（Beta 分布），交流侧 6 MW。
全部是假设，只用于打通流程，不能用于工程结论。

    python cases/synth-dualbus/make_profiles.py
"""

import csv
import math
import random
from pathlib import Path

HOURS, SEED = 8760, 20261203


def rows():
    rng = random.Random(SEED)
    cloud = [rng.betavariate(4, 1.5) for _ in range(HOURS // 24 + 1)]
    for h in range(HOURS):
        hod, day = h % 24, h // 24
        lf = min(0.95, max(0.70, 0.825 + 0.10 * math.sin((hod - 9) / 24 * 2 * math.pi) + rng.gauss(0, 0.01)))
        season = 0.75 + 0.25 * math.cos((day - 172) / 365 * 2 * math.pi)
        pv = 6.0 * max(0.0, math.sin((hod - 6) / 12 * math.pi)) * season * cloud[day]
        yield {"LOAD_CRIT": round(8.0 * lf, 4), "LOAD_FLEX": round(8.0 * lf, 4), "PV1": round(pv, 4)}


if __name__ == "__main__":
    out = Path(__file__).with_name("profiles.csv")
    with open(out, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["LOAD_CRIT", "LOAD_FLEX", "PV1"])
        w.writeheader()
        w.writerows(rows())
    print(f"wrote {out}")
