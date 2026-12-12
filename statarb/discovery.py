"""Automated crypto pair discovery on a FORMATION (training) window only. Returns every tested pair (accepted and
rejected, with reason) so failures are retained in the candidate database. Correlation is only a pre-filter:
a pair must pass Engle-Granger cointegration with FDR control, residual stationarity, a sensible half-life, a stable
hedge ratio and no detected structural break before it is accepted. cfg: dict (configs/platform.json "statarb")."""
from __future__ import annotations

import itertools
import warnings

import numpy as np
import pandas as pd

from . import stats


def screen_pairs(logp: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    """logp: formation-window log prices (rows = bars, cols = symbols, one exchange, one quote).
    Columns with any missing bar are excluded (never filled)."""
    cfg = _Cfg(cfg)
    cols = [c for c in logp.columns if logp[c].notna().all()]
    rets = logp[cols].diff().dropna()
    corr = rets.corr()
    pcorr = logp[cols].corr()
    half = len(logp) // 2
    rows = []
    for a, b in itertools.combinations(cols, 2):
        rows.append({"a": a, "b": b, "corr": float(corr.loc[a, b]), "price_corr": float(pcorr.loc[a, b])})
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    df["status"], df["reason"] = "tested", ""
    for k in ("eg_stat", "eg_p", "adf_p", "kpss_p", "alpha", "beta", "half_life", "beta_drift", "spread_sd", "mean_shift_sd", "var_ratio", "johansen_rank"):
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
        stab = stats.spread_stability(res)
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                jr = stats.johansen(np.column_stack([logp[y].values, logp[x].values]))["rank"]
        except Exception:
            jr = np.nan
        df.loc[i, ["y", "x", "eg_stat", "eg_p", "adf_p", "kpss_p", "alpha", "beta", "half_life",
                   "beta_drift", "spread_sd", "mean_shift_sd", "var_ratio", "johansen_rank"]] = [
            y, x, stat, p, adf_p, kp, al, be, stats.half_life(res), abs(be2 / be1 - 1) if be1 else np.inf, res.std(),
            stab["mean_shift_sd"], stab["var_ratio"], jr]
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
        if r["mean_shift_sd"] > 1.0 or not (1 / 3 <= r["var_ratio"] <= 3):
            return "structural_break"
        return ""

    df["reason"] = df.apply(verdict, axis=1)
    df["status"] = np.where(df["reason"] == "", "valid", "rejected")
    # rank valid by EG p-value (Johansen rank reported as confirmation); greedy cap per asset and in total
    df["selected"] = False
    used: dict = {}
    n_sel = 0
    for i in df[df["status"] == "valid"].sort_values("eg_p").index:
        y, x = df.at[i, "y"], df.at[i, "x"]
        if n_sel >= cfg.max_pairs or used.get(y, 0) >= cfg.max_pairs_per_asset \
                or used.get(x, 0) >= cfg.max_pairs_per_asset:
            continue
        df.at[i, "selected"] = True
        used[y] = used.get(y, 0) + 1
        used[x] = used.get(x, 0) + 1
        n_sel += 1
    return df


class _Cfg:
    def __init__(self, d):
        self.__dict__.update(d)
