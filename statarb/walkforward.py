"""Walk-forward engine, chronological splits, experiment log, test-set lock, pass/fail assessment."""
from __future__ import annotations

import json
import os
import subprocess
import time

import numpy as np
import pandas as pd

from . import backtest, discovery, metrics


def chrono_splits(n: int, train=0.6, val=0.2):
    a, b = int(n * train), int(n * (train + val))
    return {"train": (0, a), "validation": (a, b), "test": (b, n)}


class Runner:
    def __init__(self, prices, sectors=None, volume=None, log_path="results/experiments.jsonl",
                 cand_path="results/candidates.csv"):
        self.prices, self.sectors = prices, sectors
        self.adv = (prices * volume).rolling(20).mean() if volume is not None else None
        self.mkt = prices.pct_change().mean(axis=1)
        self.log_path, self.cand_path = log_path, cand_path
        self.data_ref = pd.util.hash_pandas_object(prices.round(6)).sum().item()
        self._dcache: dict = {}
        os.makedirs(os.path.dirname(log_path) or ".", exist_ok=True)

    def _pairs(self, cfg, t0):
        key = (cfg.discovery_key(), t0)
        if key not in self._dcache:
            F = cfg.formation_days
            lp = np.log(self.prices.iloc[t0 - F:t0])
            adv = self.adv.iloc[t0 - 1] if self.adv is not None else None
            df = discovery.screen_pairs(lp, cfg, self.sectors, adv)
            if len(df):
                df.insert(0, "fold_start", self.prices.index[t0])
            self._dcache[key] = df
        return self._dcache[key]

    def walk_forward(self, cfg, seg: tuple[int, int]) -> dict:
        F, T = cfg.formation_days, cfg.test_days
        t0 = max(seg[0], F)
        res, cands, daily, trades = [], [], [], []
        while t0 + T <= seg[1]:
            df = self._pairs(cfg, t0)
            cands.append(df)
            sel = df[df["selected"]] if len(df) else df
            if len(sel):
                sl = self.prices.iloc[t0 - F:t0 + T]
                r = backtest.simulate(sl, sel, cfg, test_start=F, adv=None if self.adv is None else self.adv.iloc[t0 - F:t0 + T])
                daily.append(r.daily)
                trades.append(r.trades)
            else:
                daily.append(pd.DataFrame({"pnl": 0.0, "gross": 0.0, "net_dollar": 0.0, "cost": 0.0},
                                          index=self.prices.index[t0:t0 + T]))
            res.append({"fold_start": self.prices.index[t0], "n_valid": int((df["status"] == "valid").sum()) if len(df) else 0,
                        "n_selected": len(sel)})
            t0 += T
        if not daily:
            return {"metrics": {"n_days": 0}, "daily": pd.DataFrame(), "trades": pd.DataFrame(), "folds": pd.DataFrame(), "cands": pd.DataFrame()}
        d = pd.concat(daily)
        tr = pd.concat([t for t in trades if len(t)]) if any(len(t) for t in trades) else pd.DataFrame()
        m = metrics.compute(d, tr, cfg.capital, self.mkt)
        return {"metrics": m, "daily": d, "trades": tr, "folds": pd.DataFrame(res),
                "cands": pd.concat([c for c in cands if len(c)]) if any(len(c) for c in cands) else pd.DataFrame()}

    def log(self, name: str, cfg, seg_name: str, out: dict, extra: dict | None = None):
        """Append EVERY experiment (failed ones included) to the JSONL log."""
        try:
            git = subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], stderr=subprocess.DEVNULL).decode().strip()
        except Exception:
            git = "none"
        rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "experiment": name, "segment": seg_name, "cfg_hash": cfg.hash(),
               "config": cfg.to_dict(), "data_ref": str(self.data_ref), "git": git, "metrics": out["metrics"], **(extra or {})}
        with open(self.log_path, "a") as f:
            f.write(json.dumps(rec, default=str) + "\n")

    def grid(self, base, grid: dict, seg_name: str, seg: tuple[int, int], name="grid") -> pd.DataFrame:
        import itertools
        keys = list(grid)
        rows = []
        for vals in itertools.product(*grid.values()):
            cfg = base.replace(**dict(zip(keys, vals)))
            out = self.walk_forward(cfg, seg)
            self.log(name, cfg, seg_name, out)
            m = out["metrics"]
            rows.append({**dict(zip(keys, vals)), "cfg_hash": cfg.hash(), **{k: m.get(k, np.nan) for k in
                         ("net_profit", "sharpe", "max_drawdown", "n_trades", "win_rate", "t_stat")}})
        return pd.DataFrame(rows)

    def final_test(self, cfg, seg, lock="results/test_lock.json", force=False):
        """The untouched test segment may be evaluated ONCE per research decision (lock file)."""
        if os.path.exists(lock) and not force:
            raise RuntimeError(f"test set already consumed ({lock}); a re-run needs force=True and a documented research revision")
        out = self.walk_forward(cfg, seg)
        self.log("final_test", cfg, "test", out)
        json.dump({"cfg_hash": cfg.hash(), "ts": time.time()}, open(lock, "w"))
        return out


def assess(test_out: dict, cfg, runner: Runner, neighbour_frac_pos: float, n_trials: int, lookahead_ok: bool,
           min_trades=100, max_dd=0.20, min_sharpe=0.5) -> dict:
    """Section-13 gates. Returns dict of gate -> (pass, detail). ALL must pass."""
    from scipy import stats as sps
    m = test_out["metrics"]
    seg_idx = test_out["daily"].index
    gates = {}
    gates["oos_net_positive"] = (m.get("net_profit", 0) > 0 and m.get("sharpe", 0) >= min_sharpe, f"net={m.get('net_profit', 0):.0f} sharpe={m.get('sharpe', 0):.2f}")
    gates["drawdown"] = (m.get("max_drawdown", -1) >= -max_dd, f"maxDD={m.get('max_drawdown', np.nan):.1%}")
    gates["trade_count"] = (m.get("n_trades", 0) >= min_trades, f"n={m.get('n_trades', 0)}")
    p1 = 1 - sps.t.cdf(m.get("t_stat", 0), max(m.get("n_days", 2) - 1, 1))
    p_adj = 1 - (1 - p1) ** max(n_trials, 1)           # Sidak over all configs tried
    gates["statistical_evidence"] = (p_adj < 0.05, f"t={m.get('t_stat', 0):.2f} p={p1:.4f} trials-adj p={p_adj:.4f} (n_trials={n_trials})")
    gates["param_robustness"] = (neighbour_frac_pos >= 0.6, f"{neighbour_frac_pos:.0%} of validation grid net-Sharpe>0")
    gates["no_lookahead"] = (lookahead_ok, "truncation test")
    hi = runner.walk_forward(cfg.replace(costs=cfg.costs.scaled(2.0)), (seg_idx_to_pos(runner, seg_idx)))["metrics"]
    gates["cost_sensitivity_2x"] = (hi.get("net_profit", 0) > 0, f"net@2x costs={hi.get('net_profit', 0):.0f}")
    reg = metrics.by_regime(test_out["daily"], cfg.capital, runner.mkt)
    pos = float((reg["net_profit"] > 0).mean()) if len(reg) else 0.0
    gates["regime_stability"] = (pos >= 2 / 3, f"{pos:.0%} of year/vol regimes net-positive")
    return gates


def seg_idx_to_pos(runner, idx):
    a = runner.prices.index.get_loc(idx[0])
    return (a, a + len(idx))
