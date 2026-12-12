"""Data-quality checks for 24/7 crypto candles and order books.
Policy: impossible rows (non-positive/NaN price, high<low, OHLC inconsistent, negative volume, future or still-forming
candle) are REJECTED before storage and counted. Everything else (gaps, outliers, flat runs, cross-exchange deviations)
is REPORTED, never filled, dropped or altered: a filled gap can fabricate a trading opportunity."""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from core.util import now_ms, tf_ms


def validate_rows(rows, timeframe, now=None):
    """rows: [(ts, o, h, l, c, v)] from an exchange. Returns (good_rows_sorted_unique, rejected: dict[reason]=count).
    The newest candle is rejected while still forming (ts + tf > now): it would change after we stored it."""
    now = now or now_ms()
    step = tf_ms(timeframe)
    good, rej, seen = [], {}, set()

    def bad(r):
        rej[r] = rej.get(r, 0) + 1
    for r in rows:
        ts, o, h, l, c, v = r[:6]
        vals = (o, h, l, c)
        if any(x is None or (isinstance(x, float) and math.isnan(x)) for x in vals):
            bad("nan_price"); continue
        o, h, l, c = map(float, vals)
        v = float(v or 0)
        if min(o, h, l, c) <= 0:
            bad("nonpositive_price"); continue
        if h < max(o, c, l) - 1e-12 or l > min(o, c, h) + 1e-12:
            bad("ohlc_inconsistent"); continue
        if v < 0:
            bad("negative_volume"); continue
        if ts % step:
            bad("misaligned_timestamp"); continue
        if ts + step > now:
            bad("incomplete_or_future"); continue
        if ts in seen:
            bad("duplicate_in_batch"); continue
        seen.add(ts)
        good.append((int(ts), o, h, l, c, v))
    good.sort()
    return good, rej


def check_series(df: pd.DataFrame, timeframe: str, max_ret: float | None = None) -> dict:
    """Report on a stored series (index = UTC timestamps). Never mutates df."""
    st = {"n": int(len(df))}
    warn, hard = [], []
    if df.empty:
        return {"ok": False, "hard": ["empty"], "warnings": [], "stats": st}
    idx = df.index
    st["first"], st["last"] = str(idx.min()), str(idx.max())
    if idx.duplicated().any():
        hard.append(f"{int(idx.duplicated().sum())} duplicate timestamps")
    if not idx.is_monotonic_increasing:
        hard.append("timestamps out of order")
    step = pd.Timedelta(milliseconds=tf_ms(timeframe))
    expected = int((idx.max() - idx.min()) / step) + 1
    st["expected"], st["missing"] = expected, expected - len(idx)
    st["coverage"] = round(len(idx) / expected, 4) if expected else None
    gaps = idx.to_series().diff()
    big = gaps[gaps > step]
    st["gaps"] = int(len(big))
    st["largest_gap_bars"] = int((big.max() / step) - 1) if len(big) else 0
    if st["missing"]:
        warn.append(f"{st['missing']} missing candles in {st['gaps']} gaps (largest {st['largest_gap_bars']} bars); NOT filled")
    r = np.log(df["close"]).diff().dropna()
    if len(r) > 30:
        mad = (r - r.median()).abs().median() or 1e-12
        z = (r - r.median()).abs() / (1.4826 * mad)
        lim = max_ret if max_ret is not None else 0.25
        st["return_outliers"] = int(((z > 15) & (r.abs() > lim / 5)).sum())
        st["extreme_moves"] = int((r.abs() > lim).sum())
        if st["extreme_moves"]:
            warn.append(f"{st['extreme_moves']} log-returns beyond {lim:.0%} (possible bad tick)")
    st["zero_volume_frac"] = float((df["volume"] == 0).mean())
    if st["zero_volume_frac"] > 0.05:
        warn.append(f"{st['zero_volume_frac']:.1%} zero-volume candles (illiquid)")
    flat = (df["close"].diff() == 0).astype(int)
    st["longest_flat_run"] = int(flat.groupby((flat == 0).cumsum()).sum().max()) if len(flat) else 0
    if st["longest_flat_run"] >= 24:
        warn.append(f"stale price: {st['longest_flat_run']} unchanged closes")
    return {"ok": not hard, "hard": hard, "warnings": warn, "stats": st}


def cross_exchange_deviation(closes: pd.DataFrame, threshold=0.05) -> dict:
    """closes: ts x exchange for ONE equivalent instrument (same base AND quote). Flags bars where an exchange
    deviates from the cross-exchange median by more than threshold (abnormal price / wrong mapping)."""
    med = closes.median(axis=1)
    dev = closes.div(med, axis=0) - 1
    flags = (dev.abs() > threshold)
    return {"bars": int(len(closes)), "flagged": {c: int(flags[c].sum()) for c in closes},
            "max_abs_dev": {c: float(dev[c].abs().max()) if dev[c].notna().any() else None for c in closes}}


def book_problems(ob, max_age_ms: int, now=None) -> list[str]:
    """Reasons an order book must NOT be treated as executable. Empty list = usable."""
    p = []
    if not ob.bids or not ob.asks:
        p.append("empty_side")
    elif ob.crossed:
        p.append("crossed")
    if ob.is_stale(max_age_ms, now):
        p.append("stale")
    for side, desc in ((ob.bids, True), (ob.asks, False)):
        prices = [x[0] for x in side]
        if prices != sorted(prices, reverse=desc):
            p.append("unsorted"); break
        if any(s <= 0 or q <= 0 for q, s in side):
            p.append("nonpositive_level"); break
    return p
