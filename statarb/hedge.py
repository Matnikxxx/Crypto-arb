"""Hedge ratio / spread estimation. Every value at row t uses data up to and including t only
(static: fit window must end before the first traded day)."""
from __future__ import annotations

import numpy as np
import pandas as pd

from .stats import ols


def _kalman(y: np.ndarray, x: np.ndarray, w: int, delta: float):
    n = len(y)
    X = np.column_stack([x, np.ones(n)])
    th = np.linalg.lstsq(X[:w], y[:w], rcond=None)[0]
    res = y[:w] - X[:w] @ th
    ve = max(res.var(ddof=2), 1e-10)
    P = ve * np.linalg.inv(X[:w].T @ X[:w])
    Q = np.eye(2) * delta
    spread, beta, alpha = (np.full(n, np.nan) for _ in range(3))
    for t in range(w, n):
        Pp = P + Q
        xt = X[t]
        e = y[t] - xt @ th                 # prior-state innovation = spread (no look-ahead)
        S = xt @ Pp @ xt + ve
        K = Pp @ xt / S
        th = th + K * e
        P = Pp - np.outer(K, xt) @ Pp
        spread[t], beta[t], alpha[t] = e, th[0], th[1]
    return spread, beta, alpha


def compute(ly: pd.Series, lx: pd.Series, method: str, window: int, fit_end: int, delta: float = 1e-5):
    """Return DataFrame[spread, beta, alpha] on ly.index. spread = ly - alpha - beta*lx (log prices)."""
    if method == "static":
        a, b, _ = ols(ly.values[:fit_end], lx.values[:fit_end])
        beta = pd.Series(b, index=ly.index)
        alpha = pd.Series(a, index=ly.index)
        spread = ly - a - b * lx
    elif method in ("rolling", "expanding"):
        r = (lambda s: s.rolling(window)) if method == "rolling" else (lambda s: s.expanding(min_periods=window))
        beta = r(ly).cov(lx) / r(lx).var()
        alpha = r(ly).mean() - beta * r(lx).mean()
        spread = ly - alpha - beta * lx
    elif method == "kalman":
        s, b, a = _kalman(ly.values, lx.values, window, delta)
        spread, beta, alpha = (pd.Series(v, index=ly.index) for v in (s, b, a))
    else:
        raise ValueError(f"unknown hedge method {method}")
    return pd.DataFrame({"spread": spread, "beta": beta, "alpha": alpha})


def zscore(spread: pd.Series, window: int) -> pd.Series:
    return (spread - spread.rolling(window).mean()) / spread.rolling(window).std()
