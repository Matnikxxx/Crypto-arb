"""Cross-exchange arbitrage research pipeline.
  python run_xarb.py                   synthetic planted-mispricing universe (machinery validation)
  python run_xarb.py --null            no true mispricing: must NOT pass
  python run_xarb.py --top-only        data-limited (no depth): must be UNVERIFIED
  python run_xarb.py --source twelvedata   coverage/entitlement report; UNVERIFIED unless depth quotes supplied"""
import argparse
import os
import warnings

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from xarb import analysis, coverage, engine, instruments, synthetic
from xarb.engine import XConfig

warnings.filterwarnings("ignore")
ap = argparse.ArgumentParser()
ap.add_argument("--source", default="synthetic", choices=["synthetic", "twelvedata"])
ap.add_argument("--null", action="store_true")
ap.add_argument("--top-only", action="store_true")
ap.add_argument("--days", type=int, default=250)
ap.add_argument("--seed", type=int, default=1)
ap.add_argument("--out", default="results_xarb")
a = ap.parse_args()
os.makedirs(f"{a.out}/figures", exist_ok=True)
for f in ("experiments.jsonl", "test_lock.json"):
    if os.path.exists(f"{a.out}/{f}"):
        os.remove(f"{a.out}/{f}")

if a.source == "twelvedata":
    # coverage from STORED xarb data only (collect first). No bid/ask or depth is ever fabricated.
    from marketdata.store import DatasetStore
    st = DatasetStore("xarb")
    close, _ = st.load_panels()
    caps = os.path.join(st.base, "capabilities.json")
    cov = coverage.coverage_report({c: close[[c]].rename(columns={c: "close"}).dropna() for c in close}, None)
    cov.to_csv(f"{a.out}/coverage.csv", index=False)
    open(f"{a.out}/REPORT.md", "w").write(
        "# Cross-exchange arbitrage — UNVERIFIED (data-limited)\n\nOnly daily candles / last prices available; no timestamped bid/ask or depth.\n"
        "Daily closes of different venues are non-synchronous, so daily discrepancies are preliminary only (never Class A).\n\n"
        + cov.to_markdown(index=False) + f"\n\nProvider capability probe: `{caps}` (see data/xarb/reports/data_gaps.md).\n"
        "\n**Needed:** timestamped bid/ask quotes (+ depth) from both venues, historical FX at quote timestamps, verified ISIN/ADR-ratio metadata.\n")
    raise SystemExit("coverage report written; verdict UNVERIFIED")

d = synthetic.make(n_days=a.days, seed=a.seed, null=a.null)
if a.top_only:
    for k in "AB":
        d[k] = d[k][["ask_px1", "ask_sz1", "bid_px1", "bid_sz1", "age_s"]]
M = engine.Market(d)
lab = analysis.Lab(M, log_path=f"{a.out}/experiments.jsonl")
sg = analysis.segments(M)
base = XConfig()
grid = {"trade_size_usd": [10_000, 50_000], "min_net_bps": [3.0, 6.0, 10.0], "delay_ms_a": [10, 500, 2000],
        "leg_order": ["parallel", "buy_first"], "limit_slip_bps": [3.0, 10.0]}
print("train grid ..."); tr = lab.grid(base, grid, sg["train"], "train", "grid_train")
print("validation grid ..."); va = lab.grid(base, grid, sg["validation"], "validation", "grid_val")
tr.to_csv(f"{a.out}/grid_train.csv", index=False); va.to_csv(f"{a.out}/grid_validation.csv", index=False)
m = va.merge(tr[["cfg_hash", "net_roi"]], on="cfg_hash", suffixes=("", "_train"))
cand = m[(m.n_exec >= 30)]
pick = cand[cand.net_roi_train > 0].sort_values("net_roi", ascending=False)
best = (pick if len(pick) else cand if len(cand) else m).sort_values("net_roi", ascending=False).iloc[0]
cfg = base.replace(**{k: (v.item() if hasattr(v, "item") else v) for k, v in best[list(grid)].items()})
print("selected:", {k: best[k] for k in grid})
res, tm = lab.final_test(cfg, sg["test"], f"{a.out}/test_lock.json")
age = np.median(np.maximum(M.V["A"]["age"][sg["test"][0]:], M.V["B"]["age"][sg["test"][0]:]))
verdict = analysis.assess(lab, cfg, sg["test"], res, tm, float((va.net_profit > 0).mean()), len(tr) + len(va), age)
ep, ex = res["episodes"], res["execs"]
ep.to_csv(f"{a.out}/opportunities.csv", index=False)
ex.to_csv(f"{a.out}/executions.csv", index=False)
instruments.registry_frame([M.A_inst, M.B_inst] and [tuple(d["instruments"])]).to_csv(f"{a.out}/registry.csv", index=False)

# figures
if len(ex):
    s = ex.set_index("ts")["net_pnl"].cumsum()
    fig, ax = plt.subplots(figsize=(8, 3)); ax.step(s.index, s.values); ax.set_title("Out-of-sample cumulative net P&L"); fig.tight_layout(); fig.savefig(f"{a.out}/figures/equity.png", dpi=110); plt.close(fig)
fig, ax = plt.subplots(1, 2, figsize=(10, 3))
ax[0].hist(ep["gross_bps"].clip(upper=60), bins=40); ax[0].set_title("Gross discrepancy (bps)")
ax[1].hist(ep["duration_s"].clip(upper=300), bins=30); ax[1].set_title("Opportunity duration (s)")
fig.tight_layout(); fig.savefig(f"{a.out}/figures/spread_duration.png", dpi=110); plt.close(fig)
i0 = sg["test"][0]
fig, ax = plt.subplots(figsize=(9, 3)); sl = slice(i0, i0 + 360)
ax.plot(M.idx[sl], M.askA[sl], label="A ask (USD)"); ax.plot(M.idx[sl], M.bidBe[sl], label="B bid -> USD (FX-aligned)"); ax.legend(); ax.set_title("Currency-adjusted comparison")
fig.tight_layout(); fig.savefig(f"{a.out}/figures/fx_adjusted.png", dpi=110); plt.close(fig)
if M.mode == "depth":
    fig, ax = plt.subplots(figsize=(5, 3)); j = i0 + 100
    ax.barh(M.V["A"]["ask_px"][j], M.V["A"]["ask_sz"][j], height=.02, label="A asks"); ax.barh(M.V["A"]["bid_px"][j], M.V["A"]["bid_sz"][j], height=.02, label="A bids")
    ax.legend(); ax.set_title("Order-book depth (venue A, sample bar)"); fig.tight_layout(); fig.savefig(f"{a.out}/figures/depth.png", dpi=110); plt.close(fig)

def f(v):
    return f"{v:.4g}" if isinstance(v, (int, float, np.floating)) else str(v)
L = [f"# Cross-exchange arbitrage research report", "",
     f"**Data:** SYNTHETIC two-venue dual listing (seed={a.seed}, null={a.null}, top_only={a.top_only}); data_mode=`{M.mode}`. Machinery validation only — proves nothing about real markets.", "",
     f"## Verdict: {verdict['verdict']}", "", "| Gate | Result | Detail |", "|---|---|---|"]
L += [f"| {k} | {'PASS' if ok else 'FAIL'} | {dd} |" for k, (ok, dd) in verdict["gates"].items()]
L += ["", "## Classification of detected opportunities (test segment)", "", ep.groupby(["class", "reason"]).size().rename("n").reset_index().to_markdown(index=False),
      "", "## Execution outcomes (test segment)", "", (ex.status.value_counts().rename("n").reset_index().to_markdown(index=False) if len(ex) else "no executions"),
      "", "## Test metrics (net of costs)", "", "| metric | value |", "|---|---|"] + [f"| {k} | {f(v)} |" for k, v in tm.items() if k != "opportunities_by_utc_hour"]
L += ["", f"## Grid: {len(tr) + len(va)} configs tried (all in experiments.jsonl); validation net>0: {(va.net_profit > 0).mean():.0%}",
      "", "## Limitations", "- 10s bars: min delay one bar; sub-second opportunities not representable.", "- Session calendars have no holidays/half-days.",
      "- Pool rebalancing is instantaneous (settlement/transfer lag not modelled; cost only).", "- Tax (UK stamp duty) rates are assumptions; verify per instrument.",
      "- Synthetic latent-price process; real venue microstructure differs."]
open(f"{a.out}/REPORT.md", "w").write("\n".join(L))
print("\n".join(L[:20]))
