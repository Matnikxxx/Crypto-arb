"""Synthetic universes with KNOWN ground truth. Used to validate the machinery (discovery recall,
false-positive control, no look-ahead, cost accounting). Says nothing about real-market edge."""
from __future__ import annotations

import numpy as np
import pandas as pd


def make_universe(n_days=2500, n_sectors=4, per_sector=10, n_coint=6, n_break=1, seed=0,
                  hl_range=(8, 20), null=False, start="2014-01-02"):
    """Returns (prices, volume, sectors, truth). null=True: no cointegrated pairs at all."""
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range(start, periods=n_days)
    mkt = rng.normal(0.0003, 0.008, n_days)
    logp, sectors, truth = {}, {}, {"coint": [], "broken": []}
    k = 0
    for s in range(n_sectors):
        sec = rng.normal(0, 0.006, n_days)
        for j in range(per_sector):
            name = f"S{s}_{j:02d}"
            idio = rng.normal(0, 0.012, n_days)
            r = rng.uniform(0.6, 1.3) * mkt + rng.uniform(0.5, 1.2) * sec + idio
            logp[name] = np.log(rng.uniform(20, 200)) + np.cumsum(r)
            sectors[name] = f"SEC{s}"
    names = list(logp)
    if not null:
        for c in range(n_coint + n_break):
            a, b = names[2 * c * 2 % len(names)], names[(2 * c * 2 + 1) % len(names)]
            hl = rng.uniform(*hl_range)
            phi = 0.5 ** (1 / hl)
            sd = rng.uniform(0.02, 0.035)
            e = rng.normal(0, sd * np.sqrt(1 - phi ** 2), n_days)
            s_ = np.zeros(n_days)
            for t in range(1, n_days):
                s_[t] = phi * s_[t - 1] + e[t]
            beta = rng.uniform(0.7, 1.3)
            if c >= n_coint:                       # relationship dies halfway: spread becomes a random walk
                cut = n_days // 2
                s_[cut:] = s_[cut - 1] + np.cumsum(rng.normal(0, 0.012, n_days - cut))
                truth["broken"].append((a, b))
            else:
                truth["coint"].append((a, b))
            logp[b] = logp[a] * beta + 0.5 + s_
            sectors[b] = sectors[a]
    prices = pd.DataFrame({k_: np.exp(v) for k_, v in logp.items()}, index=idx)
    volume = pd.DataFrame(rng.lognormal(15, 0.3, prices.shape), index=idx, columns=prices.columns)
    return prices, volume, sectors, truth
