"""Automated pair discovery on a FORMATION window only. Returns every tested pair (accepted and
rejected, with reason) so failures are retained in the candidate database."""
from __future__ import annotations

import itertools

import numpy as np
import pandas as pd

from . import stats


def screen_pairs(logp: pd.DataFrame, cfg, sectors: dict | None = None, adv: pd.Series | None = None) -> pd.DataFrame:
    """logp: formation-window log prices (rows = dates). adv: mean dollar volume per symbol."""
    cols = [c for c in logp.columns if logp[c].notna().all()]
    if cfg.min_adv_usd > 0 and adv is not None:
        cols = [c for c in cols if adv.get(c, 0) >= cfg.min_adv_usd]
    rets = logp[cols].diff().dropna()
    corr = rets.corr()
    half = len(logp) // 2
    rows = []
    for a, b in itertools.combinations(cols, 2):
        if cfg.same_sector_only and sectors and sectors.get(a) != sectors.get(b):
            continue
        rows.append({"a": a, "b": b, "corr": float(corr.loc[a, b])})
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    df["status"], df["reason"] = "tested", ""
    for k in ("eg_stat", "eg_p", "adf_p", "kpss_p", "alpha", "beta", "half_life", "beta_drift", "spread_sd"):
        df[k] = np.nan
    df["y"], df["x"] = None, None
    cand = df["corr"] >= cfg.corr_min
    df.loc[~cand, ["status", "reason"]] = ["rejected", "corr_below_min"]
    # Engle-Granger on correlation survivors; m for FDR = number of pairs actually tested.
    for i in df.index[cand]:
        a, b = df.at[i, "a"], df.at[i, "b"]
        stat, p, y_first = stats.eg_test(logp[a].values, logp[b].values)
        y, x = (a, b) if y_first else (b, a)
        al, be, res = stats.ols(logp[y].values, logp[x].values)
        _, adf_p = stats.adf(res)
        _, kp = stats.kpss_test(res)
        _, be1, _ = stats.ols(logp[y].values[:half], logp[x].values[:half])
        _, be2, _ = stats.ols(logp[y].values[half:], logp[x].values[half:])
        df.loc[i, ["y", "x", "eg_stat", "eg_p", "adf_p", "kpss_p", "alpha", "beta", "half_life",
                   "beta_drift", "spread_sd"]] = [y, x, stat, p, adf_p, kp, al, be, stats.half_life(res),
                                                   abs(be2 / be1 - 1) if be1 else np.inf, res.std()]
    tested = df["eg_p"].notna()
    df["fdr_q"] = np.nan
    df.loc[tested, "fdr_q"] = stats.bh_qvalues(df.loc[tested, "eg_p"].values)
    df["n_tests"] = int(tested.sum())

    def verdict(r):
        if r["status"] == "rejected":
            return r["reason"]
        if not r["fdr_q"] <= cfg.fdr_alpha:
            return "fails_fdr"
        if not r["adf_p"] <= cfg.adf_alpha:
            return "adf_not_stationary"
        if cfg.require_kpss and r["kpss_p"] < 0.05:
            return "kpss_rejects_stationarity"
        if not r["beta"] > 0:
            return "nonpositive_hedge_ratio"
        if not cfg.halflife_min <= r["half_life"] <= cfg.halflife_max:
            return "halflife_out_of_range"
        if r["beta_drift"] > cfg.beta_drift_max:
            return "unstable_hedge_ratio"
        return ""

    df["reason"] = df.apply(verdict, axis=1)
    df["status"] = np.where(df["reason"] == "", "valid", "rejected")
    # rank valid by EG p-value; greedy cap per stock and per fold
    df["selected"] = False
    used: dict = {}
    n_sel = 0
    for i in df[df["status"] == "valid"].sort_values("eg_p").index:
        y, x = df.at[i, "y"], df.at[i, "x"]
        if n_sel >= cfg.max_pairs_per_fold or used.get(y, 0) >= cfg.max_pairs_per_stock \
                or used.get(x, 0) >= cfg.max_pairs_per_stock:
            continue
        df.at[i, "selected"] = True
        used[y] = used.get(y, 0) + 1
        used[x] = used.get(x, 0) + 1
        n_sel += 1
    return df
