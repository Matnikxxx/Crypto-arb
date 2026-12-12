"""End-to-end research pipeline. --source synthetic (default; validates machinery only) or twelvedata.
Usage: python run_research.py --source synthetic --null   # null universe: edge must NOT be found"""
import argparse
import os
import warnings

import numpy as np
import pandas as pd

from statarb import data, report, synthetic
from statarb.config import Config
from statarb.walkforward import Runner, assess, chrono_splits

warnings.filterwarnings("ignore")
ap = argparse.ArgumentParser()
ap.add_argument("--source", default="synthetic", choices=["synthetic", "local", "twelvedata"])  # twelvedata == local (collect first)
ap.add_argument("--null", action="store_true")
ap.add_argument("--seed", type=int, default=1)
ap.add_argument("--out", default="results")
a = ap.parse_args()
os.makedirs(a.out, exist_ok=True)
for f in ("experiments.jsonl", "test_lock.json", "candidates.csv"):
    if os.path.exists(f"{a.out}/{f}"):
        os.remove(f"{a.out}/{f}")

if a.source == "synthetic":
    prices, volume, sectors, truth = synthetic.make_universe(null=a.null, seed=a.seed)
    note = f"SYNTHETIC (seed={a.seed}, null={a.null}). Validates machinery only; proves nothing about real markets."
else:
    from marketdata.store import DatasetStore
    close, volume = DatasetStore("statarb").load_panels()      # filled by: python -m marketdata.collect --strategy statarb
    assert close.shape[1] >= 2, "no stored statarb data: run the data-collection workflow/CLI first"
    q = data.quality_report(close)
    q.to_csv(f"{a.out}/data_quality.csv")
    assert q["pass"].all(), f"data-quality failures:\n{q[~q['pass']]}"
    prices, sectors = close.dropna(), None
    volume = volume.reindex(prices.index)[prices.columns]
    note = "Twelve Data daily, adjust=all, from data/statarb. Universe from CURRENT listings => survivorship bias present."

base = Config(same_sector_only=sectors is not None)
R = Runner(prices, sectors, volume, log_path=f"{a.out}/experiments.jsonl")
sp = chrono_splits(len(prices))
grid = {"hedge": ["static", "rolling", "kalman"], "entry_z": [1.5, 2.0, 2.5], "exit_z": [0.0, 0.5],
        "z_window": [30, 60], "stop_z": [3.5, 4.5], "max_hold": [20, 40]}
print("train grid ..."); tr = R.grid(base, grid, "train", sp["train"], "grid_train")
print("validation grid ..."); va = R.grid(base, grid, "validation", sp["validation"], "grid_val")
tr.to_csv(f"{a.out}/grid_train.csv", index=False); va.to_csv(f"{a.out}/grid_validation.csv", index=False)
# selection uses validation only; require train-positive too. Test is never consulted.
m = va.merge(tr[["cfg_hash", "sharpe"]], on="cfg_hash", suffixes=("", "_train"))
pick = m[m.sharpe_train > 0].sort_values("sharpe", ascending=False)
best = pick.iloc[0] if len(pick) else m.sort_values("sharpe", ascending=False).iloc[0]
cfg = base.replace(**{k: (v.item() if hasattr(v, "item") else v) for k, v in best[list(grid)].items()})
print("selected:", {k: best[k] for k in grid})
# robustness: share of validation configs sharing >=4 of 6 params with the pick that are net-Sharpe>0
same = (va[list(grid)] == best[list(grid)]).sum(axis=1) >= len(grid) - 2
robust = float((va.loc[same, "sharpe"] > 0).mean())
# look-ahead check (truncation) on validation-selected config
n = sp["validation"][1]
A = R.walk_forward(cfg, (0, n - 100)); B = R.walk_forward(cfg, (0, n))
ok = np.allclose(A["daily"]["pnl"].values, B["daily"].reindex(A["daily"].index)["pnl"].values, atol=1e-6)
test = R.final_test(cfg, sp["test"], lock=f"{a.out}/test_lock.json")
gates = assess(test, cfg, R, robust, n_trials=len(va) + len(tr), lookahead_ok=ok)
verdict = all(g[0] for g in gates.values())
if len(test["cands"]):
    test["cands"].to_csv(f"{a.out}/candidates.csv", index=False)
ex = None
if len(test["trades"]):
    t = test["trades"].iloc[0]; ex = (t.y, t.x, 252)
report.figures(f"{a.out}/figures", R, cfg, test, va, ex)
extras = ("## Limitations\n- Daily candles: execution profitability not proven; costs are assumptions.\n"
          "- Only market beta/net-dollar exposure reported; sector/factor (momentum, size, value) exposures not computed.\n"
          "- Fully reproducible via results/experiments.jsonl (config hash + data hash + git commit).")
report.write_md(f"{a.out}/REPORT.md", "Stat-arb research report", note, verdict, gates, test["metrics"], va, len(va) + len(tr), extras)
print(open(f"{a.out}/REPORT.md").read())
