"""Statistical tests and estimators. Report statistic, p-value; assumptions in docstrings."""
from __future__ import annotations

import warnings

import numpy as np
from statsmodels.tsa.stattools import adfuller, coint, kpss
from statsmodels.tsa.vector_ar.vecm import coint_johansen


def ols(y: np.ndarray, x: np.ndarray):
    """y = a + b x + e. Returns (a, b, resid)."""
    X = np.column_stack([np.ones(len(x)), x])
    (a, b), *_ = np.linalg.lstsq(X, y, rcond=None)
    return float(a), float(b), y - a - b * x


def adf(s: np.ndarray, maxlag: int | None = None):
    """ADF on a *generic* series (H0: unit root). NOT valid for estimated residuals
    (use eg_test: Engle-Granger critical values differ). Returns (stat, p)."""
    r = adfuller(s, maxlag=maxlag, autolag="AIC", regression="c", result_object=False)
    return float(r[0]), float(r[1])


def kpss_test(s: np.ndarray):
    """KPSS (H0: stationary). p is interpolated and clipped to [0.01, 0.10] by statsmodels."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        r = kpss(s, regression="c", nlags="auto")
    return float(r[0]), float(r[1])


def eg_test(y: np.ndarray, x: np.ndarray):
    """Engle-Granger two-step (MacKinnon p-values), tested in both orderings.
    Order is arbitrary in EG, so we keep the better ordering and Bonferroni-adjust x2.
    Returns (stat, p_adj, y_is_first)."""
    s1, p1, _ = coint(y, x, trend="c", maxlag=5, autolag="aic")
    s2, p2, _ = coint(x, y, trend="c", maxlag=5, autolag="aic")
    if p1 <= p2:
        return float(s1), min(1.0, 2 * float(p1)), True
    return float(s2), min(1.0, 2 * float(p2)), False


def johansen(data: np.ndarray, det_order: int = 0, k_ar_diff: int = 1):
    """Johansen trace test for >=2 series. Returns dict(rank at 95%, trace stats, crit95, eigvec0)."""
    r = coint_johansen(data, det_order, k_ar_diff)
    rank = 0
    for i in range(len(r.lr1)):
        if r.lr1[i] > r.cvt[i, 1]:
            rank += 1
        else:
            break
    return {"rank": rank, "trace": r.lr1.tolist(), "crit95": r.cvt[:, 1].tolist(),
            "eigvec0": r.evec[:, 0].tolist()}


def ou_fit(s: np.ndarray):
    """AR(1) discretisation of OU: s_t - s_{t-1} = a + b s_{t-1} + e.
    Returns dict(phi, theta, mu, sigma, half_life). half_life=inf if not mean-reverting.
    Model assumption only; real spreads need not be OU."""
    s = np.asarray(s, float)
    ds, lag = np.diff(s), s[:-1]
    a, b, res = ols(ds, lag)
    phi = 1.0 + b
    if not (0.0 < phi < 1.0):
        return {"phi": phi, "theta": np.nan, "mu": np.nan, "sigma": float(res.std(ddof=2)), "half_life": np.inf}
    theta = -np.log(phi)
    return {"phi": phi, "theta": theta, "mu": -a / b, "sigma": float(res.std(ddof=2)),
            "half_life": float(np.log(2) / theta)}


def half_life(s: np.ndarray) -> float:
    return ou_fit(s)["half_life"]


def bh_qvalues(p: np.ndarray) -> np.ndarray:
    """Benjamini-Hochberg adjusted p-values (q-values). Valid under independence/PRDS;
    pairs share securities so dependence exists -> treat as approximate."""
    p = np.asarray(p, float)
    n = len(p)
    if n == 0:
        return p
    order = np.argsort(p)
    q = p[order] * n / np.arange(1, n + 1)
    q = np.minimum.accumulate(q[::-1])[::-1]
    out = np.empty(n)
    out[order] = np.minimum(q, 1.0)
    return out


def holm_pvalues(p: np.ndarray) -> np.ndarray:
    p = np.asarray(p, float)
    n = len(p)
    order = np.argsort(p)
    adj = np.maximum.accumulate((n - np.arange(n)) * p[order])
    out = np.empty(n)
    out[order] = np.minimum(adj, 1.0)
    return out


def spread_stability(resid: np.ndarray) -> dict:
    """Structural-break screen for a spread: compare its two halves. mean_shift_sd = |mean2 - mean1| / overall sd,
    var_ratio = var2 / var1. (A residual CUSUM test is NOT used: it assumes iid residuals and rejects every
    mean-reverting, i.e. autocorrelated, spread.)"""
    r = np.asarray(resid, float)
    h = len(r) // 2
    a, b = r[:h], r[h:]
    sd = r.std(ddof=1) or 1e-12
    va = a.var(ddof=1) or 1e-12
    return {"mean_shift_sd": float(abs(b.mean() - a.mean()) / sd), "var_ratio": float(b.var(ddof=1) / va)}
