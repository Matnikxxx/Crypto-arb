"""Synthetic two-venue dual-listing with KNOWN planted mispricings, stale quotes and thin depth.
Validates machinery only. Venue A = US (USD, base), venue B = London (GBP)."""
from __future__ import annotations

import numpy as np
import pandas as pd

from .instruments import Instrument

L = 5


def instruments(verified=True):
    a = Instrument("DL_US", "DualCo", "DualCo plc ordinary", "DLCO", "NYSE", "XNYS", "USD", "GB00TEST0001", "ordinary",
                   tz="America/New_York", open="09:30", close="16:00", settlement_days=1,
                   issuer_id="LEI123", source="synthetic-authority", verified=verified)
    b = Instrument("DL_LN", "DualCo", "DualCo plc ordinary", "DLCO", "LSE", "XLON", "GBP", "GB00TEST0001", "ordinary",
                   tz="Europe/London", open="08:00", close="16:30", settlement_days=2,
                   issuer_id="LEI123", source="synthetic-authority", verified=verified)
    return a, b


def _books(rng, mid, half_bps, size_mean):
    n = len(mid)
    step = 1.5e-4
    lvl = np.arange(L)
    ask_px = mid[:, None] * (1 + half_bps[:, None] * 1e-4 + lvl * step)
    bid_px = mid[:, None] * (1 - half_bps[:, None] * 1e-4 - lvl * step)
    ask_sz = np.round(rng.lognormal(np.log(size_mean), 0.6, (n, L)))
    bid_sz = np.round(rng.lognormal(np.log(size_mean), 0.6, (n, L)))
    return ask_px, ask_sz, bid_px, bid_sz


def make(n_days=250, seed=0, null=False, rate_per_day=6, mean_dur_bars=8, shift_bps=(12, 45),
         p_stale=0.12, size_mean=400, start="2022-01-03", step_s=10):
    """Returns dict(grid, A, B, fx, truth, instruments). A/B are dicts of arrays (ask_px{1..L},...,age_s)."""
    rng = np.random.default_rng(seed)
    days = pd.bdate_range(start, periods=n_days)
    per_day = 2 * 3600 // step_s                       # overlap 14:30-16:30 UTC
    idx = pd.DatetimeIndex(np.concatenate([(d + pd.Timedelta("14:30:00") + pd.to_timedelta(np.arange(per_day) * step_s, "s")).values for d in days]), tz="UTC")
    n = len(idx)
    lm = np.log(80) + np.cumsum(rng.normal(0, 3.5e-4, n))
    lfx = np.log(1.27) + np.cumsum(rng.normal(0, 1.2e-4, n))
    fx = np.exp(lfx)                                    # USD per GBP
    shiftB = np.zeros(n)
    shiftA = np.zeros(n)
    truth = np.zeros(n, bool)
    if not null:
        for t in np.flatnonzero(rng.random(n) < rate_per_day / per_day):
            dur = max(2, int(rng.exponential(mean_dur_bars)))
            mag = rng.uniform(*shift_bps) * 1e-4 * rng.choice([-1, 1])
            tgt = shiftB if rng.random() < 0.5 else shiftA
            seg = slice(t, min(n, t + dur))
            tgt[seg] += mag * np.exp(-np.arange(seg.stop - seg.start) / (dur * 1.5))
            truth[seg] = True
    midA = np.exp(lm + shiftA)
    midB_true = np.exp(lm + shiftB) / fx                 # GBP
    # staleness on B (and a little on A): quote repeats and ages
    def stale(mid, p):
        keep = rng.random(n) < p
        keep[0] = False
        age = np.zeros(n)
        m = mid.copy()
        for i in range(1, n):
            if keep[i]:
                m[i] = m[i - 1]
                age[i] = age[i - 1] + step_s
        return m, age
    midB, ageB = stale(midB_true, p_stale)
    midA, ageA = stale(midA, p_stale / 4)
    out = {}
    for name, mid, age, hb in (("A", midA, ageA, rng.uniform(1.5, 3.5, n)), ("B", midB, ageB, rng.uniform(2.0, 4.5, n))):
        ap, asz, bp, bsz = _books(rng, mid, hb, size_mean)
        d = {"age_s": age}
        for l in range(L):
            d[f"ask_px{l+1}"], d[f"ask_sz{l+1}"], d[f"bid_px{l+1}"], d[f"bid_sz{l+1}"] = ap[:, l], asz[:, l], bp[:, l], bsz[:, l]
        out[name] = pd.DataFrame(d, index=idx)
    A, B = instruments()
    return {"grid": idx, "A": out["A"], "B": out["B"], "fx": pd.Series(fx, index=idx), "truth": pd.Series(truth, index=idx),
            "instruments": (A, B), "step_s": step_s}
