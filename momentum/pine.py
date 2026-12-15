"""TradingView Pine v6 built-ins, ported for strategies/CONSENSUS_MOMENTUM_V6_STRATEGY.md.

All functions take 1-D float numpy arrays (NaN = Pine `na`) and return arrays of the same length. Every value at
index i depends only on indices <= i (causal). Comparisons with NaN are False, as `na` comparisons are in Pine.
Seeding of ema/rma differs from TradingView only in the first few hundred bars; the strategy needs ~3300 bars of
warm-up, after which the seed's weight is below 1e-15."""
from __future__ import annotations

import numpy as np
import pandas as pd
from numpy.lib.stride_tricks import sliding_window_view

nan = np.nan


def _s(x):
    return pd.Series(np.asarray(x, dtype=float))


def shift(x, n):
    out = np.full(len(x), nan)
    if n < len(x):
        out[n:] = np.asarray(x, dtype=float)[:len(x) - n]
    return out


def sma(x, n):
    return _s(x).rolling(n).mean().to_numpy()


def stdev(x, n):                       # population (biased) stdev, as ta.stdev
    return _s(x).rolling(n).std(ddof=0).to_numpy()


def rsum(x, n):                        # math.sum: na if any value in the window is na
    return _s(x).rolling(n).sum().to_numpy()


def highest(x, n):
    return _s(x).rolling(n).max().to_numpy()


def lowest(x, n):
    return _s(x).rolling(n).min().to_numpy()


def _recursive(x, n, alpha):
    """Seeded with the SMA of the first n consecutive non-na values, then y = alpha*x + (1-alpha)*y[1]."""
    x = np.asarray(x, dtype=float)
    out = np.full(len(x), nan)
    ok = ~np.isnan(x)
    run = 0
    start = None
    for i in range(len(x)):
        run = run + 1 if ok[i] else 0
        if run == n:
            start = i
            break
    if start is None:
        return out
    y = x[start - n + 1:start + 1].mean()
    out[start] = y
    for i in range(start + 1, len(x)):
        if ok[i]:
            y = alpha * x[i] + (1 - alpha) * y
        out[i] = y
    return out


def rma(x, n):
    return _recursive(x, n, 1.0 / n)


def ema(x, n):
    return _recursive(x, n, 2.0 / (n + 1))


def change(x, n=1):
    x = np.asarray(x, dtype=float)
    return x - shift(x, n)


def rsi(x, n):
    d = change(x)
    up = rma(np.where(np.isnan(d), nan, np.maximum(d, 0)), n)
    dn = rma(np.where(np.isnan(d), nan, np.maximum(-d, 0)), n)
    with np.errstate(divide="ignore", invalid="ignore"):
        r = 100 - 100 / (1 + up / dn)
    r = np.where(dn == 0, 100.0, np.where(up == 0, 0.0, r))
    return np.where(np.isnan(up) | np.isnan(dn), nan, r)


def roc(x, n):
    p = shift(x, n)
    with np.errstate(divide="ignore", invalid="ignore"):
        return 100 * (np.asarray(x, dtype=float) - p) / p


def cci(src, n):
    src = np.asarray(src, dtype=float)
    out = np.full(len(src), nan)
    if len(src) < n:
        return out
    w = sliding_window_view(src, n)
    m = w.mean(axis=1)
    dev = np.abs(w - m[:, None]).mean(axis=1)
    with np.errstate(divide="ignore", invalid="ignore"):
        out[n - 1:] = (src[n - 1:] - m) / (0.015 * dev)
    return out


def tr(high, low, close):
    pc = shift(close, 1)
    t = np.maximum(high - low, np.maximum(np.abs(high - pc), np.abs(low - pc)))
    return np.where(np.isnan(pc), high - low, t)          # ta.tr(true): high-low when there is no previous close


def supertrend(high, low, close, factor, atr_period):
    """ta.supertrend; returns (line, direction) with direction -1 = uptrend, +1 = downtrend."""
    atr = rma(tr(high, low, close), atr_period)
    src = (high + low) / 2
    n = len(close)
    LB, UB, ST, D = (np.full(n, nan) for _ in range(4))
    for i in range(n):
        lb, ub = src[i] - factor * atr[i], src[i] + factor * atr[i]
        pl = 0.0 if i == 0 or np.isnan(LB[i - 1]) else LB[i - 1]      # nz(lowerBand[1])
        pu = 0.0 if i == 0 or np.isnan(UB[i - 1]) else UB[i - 1]
        c1 = close[i - 1] if i > 0 else nan
        lb = lb if (lb > pl or c1 < pl) else pl
        ub = ub if (ub < pu or c1 > pu) else pu
        if i == 0 or np.isnan(atr[i - 1]):
            d = 1
        elif ST[i - 1] == pu:
            d = -1 if close[i] > ub else 1
        else:
            d = 1 if close[i] < lb else -1
        LB[i], UB[i], D[i] = lb, ub, d
        ST[i] = lb if d == -1 else ub
    return ST, D


def obv(close, volume):
    s = np.sign(change(close))
    return np.cumsum(np.nan_to_num(s * volume))


def mfi(src, volume, n):
    d = change(src)
    upper = rsum(volume * np.where(d <= 0, 0.0, src), n)      # d=na: condition false -> src (as Pine)
    lower = rsum(volume * np.where(d >= 0, 0.0, src), n)
    with np.errstate(divide="ignore", invalid="ignore"):
        return 100.0 - 100.0 / (1.0 + upper / lower)


def percentrank(x, n):
    """ta.percentrank: 100 * (# of x[1]..x[n] <= x) / n. Defined only when x and all n previous values are defined
    (stricter than Pine during warm-up, identical afterwards; the strategy never trades on undefined inputs)."""
    x = np.asarray(x, dtype=float)
    out = np.full(len(x), nan)
    if len(x) <= n:
        return out
    w = sliding_window_view(x, n + 1)                 # w[:, :n] = previous n values, w[:, n] = current
    cur, prev = w[:, n], w[:, :n]
    r = 100.0 * (prev <= cur[:, None]).sum(axis=1) / n
    bad = np.isnan(w).any(axis=1)
    out[n:] = np.where(bad, nan, r)
    return out
