"""Figures + markdown report."""
from __future__ import annotations

import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

from . import hedge, metrics  # noqa: E402


def figures(out_dir, runner, cfg, test_out, val_grid, example=None):
    os.makedirs(out_dir, exist_ok=True)
    d = test_out["daily"]
    eq = metrics.equity(d, cfg.capital)
    fig, ax = plt.subplots(2, 1, figsize=(9, 6), sharex=True)
    ax[0].plot(eq); ax[0].set_title("Out-of-sample equity (net of costs)")
    ax[1].fill_between(eq.index, eq / eq.cummax() - 1, 0, color="C3"); ax[1].set_title("Drawdown")
    fig.tight_layout(); fig.savefig(f"{out_dir}/equity_drawdown.png", dpi=110); plt.close(fig)
    r = d["pnl"] / cfg.capital
    rs = r.rolling(126).mean() / r.rolling(126).std() * np.sqrt(252)
    fig, ax = plt.subplots(figsize=(9, 3)); ax.plot(rs); ax.axhline(0, c="k", lw=.5)
    ax.set_title("Rolling 126d net Sharpe (OOS)"); fig.tight_layout(); fig.savefig(f"{out_dir}/rolling_sharpe.png", dpi=110); plt.close(fig)
    if example is not None:
        y, x, t0 = example
        lp = np.log(runner.prices)
        h = hedge.compute(lp[y], lp[x], cfg.hedge, cfg.hedge_window, t0, cfg.kalman_delta)
        z = hedge.zscore(h["spread"], cfg.z_window)
        fig, ax = plt.subplots(2, 1, figsize=(9, 5), sharex=True)
        ax[0].plot(h["spread"]); ax[0].set_title(f"Spread {y}/{x}")
        ax[1].plot(z); [ax[1].axhline(v, c="k", lw=.5, ls="--") for v in (-cfg.entry_z, cfg.entry_z, 0)]
        ax[1].set_title("Z-score"); fig.tight_layout(); fig.savefig(f"{out_dir}/spread_zscore.png", dpi=110); plt.close(fig)
    if val_grid is not None and {"entry_z", "exit_z"} <= set(val_grid.columns):
        pv = val_grid.pivot_table(index="entry_z", columns="exit_z", values="sharpe", aggfunc="mean")
        fig, ax = plt.subplots(figsize=(5, 4)); im = ax.imshow(pv.values, cmap="RdYlGn", aspect="auto")
        ax.set_xticks(range(len(pv.columns)), pv.columns); ax.set_yticks(range(len(pv.index)), pv.index)
        ax.set_xlabel("exit_z"); ax.set_ylabel("entry_z"); ax.set_title("Validation net Sharpe (mean over other params)")
        fig.colorbar(im); fig.tight_layout(); fig.savefig(f"{out_dir}/param_sensitivity.png", dpi=110); plt.close(fig)


def write_md(path, title, source_note, verdict, gates, test_m, val_grid, n_trials, extras=""):
    L = [f"# {title}", "", f"**Data:** {source_note}", "", f"## Verdict: {'PASS (progress to independent paper trading)' if verdict else 'FAIL — not validated'}", "",
         "| Gate | Result | Detail |", "|---|---|---|"]
    L += [f"| {k} | {'PASS' if ok else 'FAIL'} | {d} |" for k, (ok, d) in gates.items()]
    L += ["", "## Out-of-sample (untouched test) metrics, net of costs", "", "| metric | value |", "|---|---|"]
    L += [f"| {k} | {v:.4g} |" if isinstance(v, (int, float, np.floating)) else f"| {k} | {v} |" for k, v in test_m.items()]
    if val_grid is not None:
        L += ["", f"## Validation grid ({n_trials} configs tried; ALL logged in results/experiments.jsonl)", "",
              f"- configs with net Sharpe > 0: {(val_grid.sharpe > 0).mean():.0%}", f"- best/median/worst Sharpe: {val_grid.sharpe.max():.2f} / {val_grid.sharpe.median():.2f} / {val_grid.sharpe.min():.2f}"]
    L += ["", extras]
    open(path, "w").write("\n".join(L))
