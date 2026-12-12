"""Data-quality checks. Report only: this module NEVER fills, drops or alters market data
(a filled gap can fabricate a trading opportunity)."""
from __future__ import annotations

import numpy as np
import pandas as pd
from pandas.tseries.holiday import (AbstractHolidayCalendar, GoodFriday, Holiday, USLaborDay,
                                    USMartinLutherKingJr, USMemorialDay, USPresidentsDay, USThanksgivingDay,
                                    nearest_workday)

INTERVAL_MIN = {"1min": 1, "5min": 5, "15min": 15, "30min": 30, "45min": 45, "1h": 60, "2h": 120, "4h": 240}


class NYSEApprox(AbstractHolidayCalendar):
    """Approximate NYSE full-day closures (no early closes, no ad-hoc closures). Missing-candle counts for
    US equities are therefore approximate: dates it flags must be reviewed, not auto-filled."""
    rules = [Holiday("NewYear", month=1, day=1, observance=nearest_workday), USMartinLutherKingJr, USPresidentsDay,
             GoodFriday, USMemorialDay, Holiday("Juneteenth", month=6, day=19, start_date="2022-01-01", observance=nearest_workday),
             Holiday("July4", month=7, day=4, observance=nearest_workday), USLaborDay, USThanksgivingDay,
             Holiday("Xmas", month=12, day=25, observance=nearest_workday)]


def check(df: pd.DataFrame, interval: str, *, kind="stock", exchange_tz="America/New_York", max_ret=None) -> dict:
    """kind: 'stock' (weekday+NYSE-holiday calendar for daily) | 'fx' (weekdays, no holidays, no volume)."""
    hard, warn, st = [], [], {"n": len(df)}
    if df.empty:
        return {"ok": False, "hard": ["empty"], "warnings": [], "stats": st}
    intraday = interval in INTERVAL_MIN
    idx = df.index
    st["first"], st["last"] = str(idx.min()), str(idx.max())
    dups = int(idx.duplicated().sum())
    st["duplicates"] = dups
    if dups:
        hard.append(f"{dups} duplicate timestamps")
    if not idx.is_monotonic_increasing:
        hard.append("timestamps not ascending")
    if intraday and (idx.tz is None or str(idx.tz) != "UTC"):
        hard.append("intraday index must be tz-aware UTC")
    if not intraday and idx.tz is not None:
        hard.append("daily index must be naive calendar dates")
    if st["last"] and pd.Timestamp(idx.max()).tz_localize(None) > pd.Timestamp.now() + pd.Timedelta(days=1):
        hard.append("timestamps in the future")
    px = df[["open", "high", "low", "close"]]
    nonpos = int((px <= 0).any(axis=1).sum()) + int(px.isna().any(axis=1).sum())
    st["nonpositive_or_nan_price"] = nonpos
    if nonpos:
        hard.append(f"{nonpos} rows with non-positive/NaN prices")
    bad = int(((df.high < df[["open", "close", "low"]].max(axis=1) - 1e-9) | (df.low > df[["open", "close", "high"]].min(axis=1) + 1e-9)).sum())
    st["ohlc_inconsistent"] = bad
    if bad:
        hard.append(f"{bad} rows violate high>=max(o,c,l) / low<=min(o,c,h)")
    if kind != "fx" and "volume" in df:
        v = df["volume"]
        if (v < 0).any():
            hard.append("negative volume")
        st["zero_volume_frac"] = float((v == 0).mean())
        if st["zero_volume_frac"] > 0.05:
            warn.append(f"{st['zero_volume_frac']:.1%} zero-volume bars")
    # --- gaps (reported, never filled) ---
    if not intraday:
        days = pd.DatetimeIndex(idx).normalize()
        exp = pd.bdate_range(days.min(), days.max())
        if kind == "stock":
            exp = exp.difference(NYSEApprox().holidays(days.min(), days.max()))
        missing = exp.difference(days)
        extra = days.difference(exp)
        st["missing_candles"], st["unexpected_candles"] = len(missing), len(extra)
        st["missing_sample"] = [str(d.date()) for d in missing[:20]]
        if len(missing):
            warn.append(f"{len(missing)} missing daily candles vs approximate calendar")
        if len(extra) and kind == "stock":
            warn.append(f"{len(extra)} candles on non-trading days (weekend/holiday)")
    else:
        step = pd.Timedelta(minutes=INTERVAL_MIN[interval])
        loc = idx.tz_convert(exchange_tz) if idx.tz is not None else idx
        s = pd.Series(loc)
        same_day = s.dt.date == s.dt.date.shift()
        gap = s.diff()
        inday_gaps = gap[same_day & (gap > step * 1.5)]
        st["intraday_gaps"] = int(len(inday_gaps))
        st["intraday_missing_bars"] = int(((inday_gaps / step).round() - 1).sum())
        if len(inday_gaps):
            warn.append(f"{len(inday_gaps)} intra-session gaps (~{st['intraday_missing_bars']} bars)")
    # --- outliers / staleness (flag only) ---
    r = df["close"].pct_change().dropna()
    lim = max_ret if max_ret is not None else (0.40 if not intraday else 0.15)
    big = r[r.abs() > lim]
    mad = (r - r.median()).abs().median() or 1e-12
    robust = r[((r - r.median()).abs() / (1.4826 * mad)) > 12] if len(r) > 30 else r.iloc[0:0]
    st["return_outliers"], st["robust_outliers"] = int(len(big)), int(len(robust))
    st["outlier_sample"] = [str(i) for i in big.index[:10]]
    if len(big):
        warn.append(f"{len(big)} returns > {lim:.0%} (bad tick or unadjusted split?)")
    run = (df["close"].diff() == 0).astype(int)
    longest = int(run.groupby((run == 0).cumsum()).sum().max()) if len(run) else 0
    st["longest_flat_run"] = longest
    if longest >= 5 and not intraday:
        warn.append(f"stale price: {longest} consecutive unchanged closes")
    return {"ok": not hard, "hard": hard, "warnings": warn, "stats": st}


def merge_incremental(old: pd.DataFrame, new: pd.DataFrame, rel_tol=1e-6):
    """Merge a re-fetched tail into stored history. Returns (merged, adjusted_flag).
    adjusted_flag=True when overlapping closes differ => back-adjustment (split/dividend) happened and the
    caller must re-download the full history to keep prices consistent."""
    ov = old.index.intersection(new.index)
    if len(ov) and not np.allclose(old.loc[ov, "close"], new.loc[ov, "close"], rtol=rel_tol, atol=0):
        return old, True
    merged = pd.concat([old[~old.index.isin(new.index)], new]).sort_index()
    return merged, False
