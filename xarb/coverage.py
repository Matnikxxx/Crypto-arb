"""Exchange coverage / data-quality report. Live probing is UNTESTED here (no key, host blocked)."""
from __future__ import annotations

import pandas as pd


def coverage_report(series: dict, quote_frames: dict | None = None) -> pd.DataFrame:
    """series: {instrument_id: daily DataFrame | None}; quote_frames: {instrument_id: DataFrame of bid/ask(/depth) | None}."""
    rows = []
    for k, df in series.items():
        q = (quote_frames or {}).get(k)
        cols = set(q.columns) if q is not None else set()
        rows.append({"instrument": k, "daily_ok": df is not None and len(df) > 0,
                     "daily_first": df.index.min() if df is not None and len(df) else None,
                     "daily_n": 0 if df is None else len(df),
                     "bid_ask": bool({"ask_px1", "bid_px1"} <= cols), "top_sizes": bool({"ask_sz1", "bid_sz1"} <= cols),
                     "depth_levels": int(sum(c.startswith("ask_px") for c in cols)),
                     "dup_ts": int(df.index.duplicated().sum()) if df is not None else None})
    r = pd.DataFrame(rows)
    r["data_mode"] = ["depth" if x >= 2 else "top" if b else "daily_only" for x, b in zip(r.depth_levels, r.top_sizes)]
    return r
