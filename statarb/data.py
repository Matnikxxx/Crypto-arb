"""Market data: Twelve Data client (cached, quota-aware), panel builder, data-quality report.
NOTE: the live client is UNTESTED against the real API in this repo's sandbox (host blocked, no key);
it is exercised only against a mocked session. Verify response shapes with a real key before relying on it."""
from __future__ import annotations

import os

import numpy as np
import pandas as pd

class TwelveData:
    """Back-compat wrapper over marketdata.twelvedata (key from TWELVE_DATA_API_KEY, Authorization header,
    shared credit ledger). Prefer `python -m marketdata.collect` + DatasetStore for bulk collection."""

    def __init__(self, apikey=None, cache_dir="data", **kw):
        from marketdata.quota import CreditLedger
        from marketdata.twelvedata import TwelveDataClient
        self.c = TwelveDataClient(apikey, ledger=CreditLedger(os.path.join(cache_dir, "_meta", "usage.json")), **kw)

    def entitlements(self) -> dict:
        return self.c.api_usage()

    def time_series(self, symbols, interval="1day", adjust="all", **kw) -> dict:
        res = self.c.candles_batch(list(symbols), interval, adjust=adjust, **kw)
        return {s: (None if isinstance(r, Exception) else r.df) for s, r in res.items()}


def build_panel(series: dict):
    """-> (close, volume) aligned on the union of dates; no forward-fill (gaps stay NaN and are reported)."""
    ok = {k: v for k, v in series.items() if v is not None and len(v)}
    return (pd.DataFrame({k: v["close"] for k, v in ok.items()}).sort_index(),
            pd.DataFrame({k: v["volume"] for k, v in ok.items()}).sort_index())


def quality_report(close: pd.DataFrame, max_ret=0.4, max_gap_days=5) -> pd.DataFrame:
    """Per-symbol checks: duplicate stamps, NaN, gaps, non-positive, suspicious jumps (unadjusted splits?)."""
    rows = []
    for c in close:
        s = close[c].dropna()
        gaps = s.index.to_series().diff().dt.days
        rows.append({"symbol": c, "n": len(s), "first": s.index.min(), "last": s.index.max(),
                     "dup_timestamps": int(s.index.duplicated().sum()),
                     "nan_in_range": int(close[c].loc[s.index.min():s.index.max()].isna().sum()),
                     "gaps_gt_limit": int((gaps > max_gap_days).sum()),
                     "nonpositive": int((s <= 0).sum()),
                     "jumps_gt_limit": int((s.pct_change().abs() > max_ret).sum())})
    df = pd.DataFrame(rows)
    df["pass"] = (df.dup_timestamps == 0) & (df.nan_in_range == 0) & (df.gaps_gt_limit == 0) & \
                 (df.nonpositive == 0) & (df.jumps_gt_limit == 0)
    return df
