"""Metrics (§8), daily-candle preliminary path, experiments, lock, and §12 gates."""
from __future__ import annotations

import json
import os
import subprocess
import time

import numpy as np
import pandas as pd

from . import engine
from .engine import Market, XConfig

ANN = 252


def summarize(res: dict) -> dict:
    ep, ex, cap, step = res["episodes"], res["execs"], res["capital"], res["step"]
    m = {"mode": res["mode"], "relationship": res["rel"], "capital": cap, "n_detected": len(ep)}
    if len(ep):
        cls = ep["class"].value_counts()
        for c in "ABCD":
            m[f"n_class_{c}"] = int(cls.get(c, 0))
        m["median_duration_s"] = float(ep["duration_s"].median())
        m["avg_discrepancy_bps"] = float(ep["gross_bps"].mean())
        m["n_executable"] = int((ep["reason"].isin(["", "negative_net_after_execution"]) | ep["class"].isin(list("ABC"))).sum())
    n_ex = len(ex)
    m["n_exec"] = n_ex
    extra = float(res["rebalance_cost"].sum()) + float(res["depositary_cost"])
    if n_ex:
        net = float(ex["net_pnl"].sum()) - extra
        gross = float(ex["gross_pnl"].sum())
        w, l = ex.net_pnl[ex.net_pnl > 0], ex.net_pnl[ex.net_pnl < 0]
        days = max((ex["ts"].max() - ex["ts"].min()).days, 1)
        daily = ex.groupby(ex["ts"].dt.normalize())["net_pnl"].sum()
        daily = daily.sub(res["rebalance_cost"], fill_value=0.0)
        full = daily.reindex(pd.bdate_range(daily.index.min(), daily.index.max(), tz="UTC"), fill_value=0.0) if daily.index.tz else daily
        r = full / cap
        eq = (1 + r).cumprod()
        m.update({
            "gross_profit": gross, "net_profit": net, "net_roi": net / cap,
            "ann_return": net / cap / (days / 365),
            "avg_profit_per_exec": net / n_ex, "profit_per_100_invested": net / cap * 100,
            "profit_factor": float(w.sum() / abs(l.sum())) if len(l) else np.inf,
            "avg_net_spread_bps": float((ex["net_pnl"] / ex["hedged_usd"].replace(0, np.nan)).mean() * 1e4),
            "pct_profitable_after_costs": float((ex.net_pnl > 0).mean()),
            "sharpe": float(r.mean() / r.std() * np.sqrt(ANN)) if r.std() > 0 else 0.0,
            "max_drawdown": float((eq / eq.cummax() - 1).min()),
            "worst_execution": float(ex.net_pnl.min()),
            "buy_fill_rate": float(ex.buy_fill.mean()), "sell_fill_rate": float(ex.sell_fill.mean()),
            "both_leg_completion": float((ex.status == "both").mean()),
            "partial_fill_rate": float((ex.status == "partial").mean()),
            "failed_rate": float(ex.status.isin(["closed", "rejected", "no_liquidity", "no_inventory", "one_leg"]).mean()),
            "avg_slippage_bps": float(ex.slippage_bps.mean()), "avg_delay_s": float(ex.delay_s.mean()),
            "max_residual_usd": float(ex.residual_usd.max()), "unhedged_usd_seconds": float(ex.unhedged_usd_s.sum()),
            "t_stat": float(ex.net_pnl.mean() / ex.net_pnl.std(ddof=1) * np.sqrt(n_ex)) if n_ex > 2 and ex.net_pnl.std() > 0 else 0.0,
            "foreign_ccy_exposure_frac": 0.5 if res["capital"] else np.nan,
        })
        hrs = ep[ep["class"].isin(list("ABC"))]["ts"].dt.hour.value_counts().sort_index().to_dict() if len(ep) else {}
        m["opportunities_by_utc_hour"] = {int(k): int(v) for k, v in hrs.items()}
        m["settlement_mismatch_days"] = None
    else:
        m.update({"net_profit": 0.0, "gross_profit": 0.0, "net_roi": 0.0, "sharpe": 0.0, "t_stat": 0.0, "max_drawdown": 0.0})
    return m


def segments(M: Market, train=0.6, val=0.2) -> dict:
    days = M.idx.normalize().unique()
    a, b = int(len(days) * train), int(len(days) * (train + val))
    cut = lambda k: int(np.searchsorted(M.idx.values, days[k].tz_convert("UTC").tz_localize(None).to_datetime64() if days[k].tzinfo else days[k].to_datetime64()))
    ia, ib = cut(a), cut(b)
    return {"train": (0, ia), "validation": (ia, ib), "test": (ib, len(M.idx))}


class Lab:
    def __init__(self, M: Market, log_path="results_xarb/experiments.jsonl"):
        self.M, self.log_path = M, log_path
        os.makedirs(os.path.dirname(log_path) or ".", exist_ok=True)
        self.data_ref = hashlib_hash(M)

    def evaluate(self, cfg: XConfig, seg, name="exp", seg_name="", log=True):
        res = engine.run(self.M, cfg, *seg)
        m = summarize(res)
        if log:
            try:
                git = subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], stderr=subprocess.DEVNULL).decode().strip()
            except Exception:
                git = "none"
            rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "experiment": name, "segment": seg_name, "cfg_hash": cfg.hash(),
                   "config": cfg.to_dict(), "data_ref": self.data_ref, "data_mode": res["mode"], "git": git, "metrics": m}
            open(self.log_path, "a").write(json.dumps(rec, default=str) + "\n")
        return res, m

    def grid(self, base: XConfig, grid: dict, seg, seg_name, name="grid"):
        import itertools
        rows = []
        for vals in itertools.product(*grid.values()):
            cfg = base.replace(**dict(zip(grid, vals)))
            _, m = self.evaluate(cfg, seg, name, seg_name)
            rows.append({**dict(zip(grid, vals)), "cfg_hash": cfg.hash(), **{k: m.get(k, np.nan) for k in ("net_profit", "net_roi", "sharpe", "n_exec", "both_leg_completion", "t_stat", "n_class_A")}})
        return pd.DataFrame(rows)

    def final_test(self, cfg, seg, lock, force=False):
        if os.path.exists(lock) and not force:
            raise RuntimeError(f"test set already consumed ({lock})")
        out = self.evaluate(cfg, seg, "final_test", "test")
        json.dump({"cfg_hash": cfg.hash(), "ts": time.time()}, open(lock, "w"))
        return out


def hashlib_hash(M):
    import hashlib
    h = hashlib.sha1()
    for a in (M.askA, M.bidA, M.askBe, M.bidBe):
        h.update(np.ascontiguousarray(a[:: max(1, len(a) // 5000)]).tobytes())
    return h.hexdigest()[:12]


def assess(lab: Lab, cfg: XConfig, seg, test_res, test_m, val_pos_frac, n_trials, quote_age_median_s) -> dict:
    """§12. Verdict PASS / FAIL / UNVERIFIED. Data-limited or unverified-equivalence => UNVERIFIED, never PASS."""
    from scipy import stats as sps
    G = {}
    strict = lab.M.rel.name in ("IDENTICAL", "DUAL_LISTED", "ADR")
    G["instrument_equivalence_verified"] = (strict, lab.M.rel.name)
    G["executable_pricing_depth"] = (test_m["mode"] == "depth", f"data_mode={test_m['mode']}")
    G["timestamp_quality"] = (quote_age_median_s <= cfg.max_quote_age_s, f"median quote age {quote_age_median_s:.0f}s")
    n = test_m.get("n_exec", 0)
    G["net_positive_oos"] = (test_m.get("net_profit", 0) > 0, f"net={test_m.get('net_profit', 0):.0f}")
    p1 = 1 - sps.t.cdf(test_m.get("t_stat", 0), max(n - 1, 1))
    padj = 1 - (1 - p1) ** max(n_trials, 1)
    G["significance_trials_adjusted"] = (n >= 30 and padj < 0.05, f"n={n} t={test_m.get('t_stat', 0):.2f} adj p={padj:.4f} trials={n_trials}")
    G["liquidity_completion"] = (test_m.get("both_leg_completion", 0) >= 0.8, f"both-leg completion {test_m.get('both_leg_completion', 0):.0%}")
    G["unhedged_exposure"] = (test_m.get("max_residual_usd", 1e18) <= 0.25 * cfg.trade_size_usd, f"max residual ${test_m.get('max_residual_usd', 0):,.0f}")
    G["capital_feasible"] = (test_m.get("net_roi", -1) > 0 and test_m["capital"] <= 1_000_000, f"capital ${test_m['capital']:,.0f}, ROI {test_m.get('net_roi', 0):.2%}")
    hi = lab.evaluate(cfg.replace(cost_mult=2.0), seg, "cost_2x", "test", log=True)[1]
    G["cost_sensitivity_2x"] = (hi.get("net_profit", 0) > 0, f"net@2x={hi.get('net_profit', 0):.0f}")
    dl = lab.evaluate(cfg.replace(delay_ms_a=cfg.delay_ms_a * 3, delay_ms_b=cfg.delay_ms_b * 3), seg, "delay_3x", "test", log=True)[1]
    G["delay_sensitivity_3x"] = (dl.get("net_profit", 0) > 0, f"net@3x delay={dl.get('net_profit', 0):.0f}")
    ex = test_res["execs"]
    if len(ex):
        q = ex.groupby(ex["ts"].dt.to_period("Q"))["net_pnl"].sum()
        frac = float((q > 0).mean())
    else:
        frac = 0.0
    G["oos_consistency"] = (frac >= 2 / 3 and val_pos_frac >= 0.5, f"{frac:.0%} of test quarters positive; {val_pos_frac:.0%} validation grid positive")
    if not (G["instrument_equivalence_verified"][0] and G["executable_pricing_depth"][0]):
        verdict = "UNVERIFIED"
    else:
        verdict = "PASS" if all(v[0] for v in G.values()) else "FAIL"
    return {"verdict": verdict, "gates": G}


def daily_preliminary(M_A, M_B, closeA: pd.Series, closeB: pd.Series, fx_close: pd.Series, fees_bps_roundtrip: float,
                      close_a_utc: pd.Series | None = None, close_b_utc: pd.Series | None = None):
    """Daily-candle PRELIMINARY discrepancy study (§7). Never Class A. Closes at different UTC times
    are non-synchronous => 'trading_hour_mismatch' (Class D) unless gap <= 30 min."""
    from .market import session_utc
    rb = M_A.ratio / M_B.ratio
    df = pd.concat({"a": closeA, "b": closeB, "fx": fx_close}, axis=1).dropna()
    eq = df["b"] * df["fx"] * rb
    prem = (eq / df["a"] - 1) * 1e4
    gaps = []
    for d in df.index:
        ca = session_utc(M_A, d)[1]
        cb = session_utc(M_B, d)[1]
        gaps.append(abs((ca - cb).total_seconds()) / 60)
    gap = pd.Series(gaps, index=df.index)
    out = pd.DataFrame({"premium_bps": prem, "close_gap_min": gap})
    out["abs_after_costs_bps"] = prem.abs() - fees_bps_roundtrip
    out["class"] = np.where(gap > 30, "D", np.where(out["abs_after_costs_bps"] > 0, "B", "D"))
    out["reason"] = np.where(gap > 30, "trading_hour_mismatch", np.where(out["abs_after_costs_bps"] > 0, "preliminary_daily_only", "negative_net"))
    return out
