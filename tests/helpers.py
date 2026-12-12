"""Deterministic TEST-ONLY data builders. Never used by research, backtests or reports."""
from __future__ import annotations

import numpy as np

from cryptoconn.models import Market, OrderBook

H = 3_600_000
T0 = 1_700_000_000_000 - (1_700_000_000_000 % H)


def market(ex, sym, active=True, taker=0.001, step=1e-6, min_amount=None, min_cost=None):
    b, q = sym.split("/")
    return Market(ex, sym, sym.replace("/", ""), b, q, "spot", True, active, amount_precision=step, precision_mode=4,
                  min_amount=min_amount, min_cost=min_cost, taker=taker, maker=taker)


def coint_pair(n=1500, beta=1.3, seed=1, half_life=12, sd=0.02):
    """log Y = 0.5 + beta * log X + OU noise; X a random walk. Returns (ts, py, px)."""
    rng = np.random.default_rng(seed)
    lx = np.log(100) + np.cumsum(rng.normal(0, 0.01, n))
    phi = 0.5 ** (1 / half_life)
    e = np.zeros(n)
    for t in range(1, n):
        e[t] = phi * e[t - 1] + rng.normal(0, sd * np.sqrt(1 - phi ** 2))
    ly = 0.5 + beta * lx + e
    ts = T0 + np.arange(n) * H
    return ts, np.exp(ly), np.exp(lx)


def candles(ts, close, vol=1000.0, seed=0):
    rng = np.random.default_rng(seed)
    op = np.r_[close[0], close[:-1]]
    hi = np.maximum(op, close) * (1 + rng.uniform(0, 0.002, len(close)))
    lo = np.minimum(op, close) * (1 - rng.uniform(0, 0.002, len(close)))
    return [(int(t), float(o), float(h), float(l), float(c), vol) for t, o, h, l, c in zip(ts, op, hi, lo, close)]


def book(ex, sym, mid, spread_bps=2, levels=10, size=0.5, ts=T0, step_bps=1):
    half = mid * spread_bps / 2e4
    bids = [(mid - half - i * mid * step_bps / 1e4, size) for i in range(levels)]
    asks = [(mid + half + i * mid * step_bps / 1e4, size) for i in range(levels)]
    return OrderBook(ex, sym, bids, asks, ts, ts, None, "test")
