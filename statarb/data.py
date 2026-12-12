"""Market data: Twelve Data client (cached, quota-aware), panel builder, data-quality report.
NOTE: the live client is UNTESTED against the real API in this repo's sandbox (host blocked, no key);
it is exercised only against a mocked session. Verify response shapes with a real key before relying on it."""
from __future__ import annotations

import json
import os
import time

import numpy as np
import pandas as pd

BASE = "https://api.twelvedata.com"


class TwelveData:
    def __init__(self, apikey=None, cache_dir="data/cache", session=None, max_per_min=8):
        self.key = apikey or os.environ.get("TWELVEDATA_API_KEY")
        self.dir = cache_dir
        os.makedirs(cache_dir, exist_ok=True)
        if session is None:
            import requests
            session = requests.Session()
        self.s = session
        self.max_per_min = max_per_min
        self._calls: list[float] = []

    def _get(self, path, **params):
        if not self.key:
            raise RuntimeError("TWELVEDATA_API_KEY not set")
        now = time.time()
        self._calls = [t for t in self._calls if now - t < 60]
        if len(self._calls) >= self.max_per_min:        # respect per-minute credit quota
            time.sleep(60 - (now - self._calls[0]) + 0.1)
        self._calls.append(time.time())
        r = self.s.get(f"{BASE}/{path}", params={**params, "apikey": self.key}, timeout=60)
        r.raise_for_status()
        j = r.json()
        if isinstance(j, dict) and j.get("status") == "error":
            raise RuntimeError(f"TwelveData error {j.get('code')}: {j.get('message')}")
        return j

    def entitlements(self) -> dict:
        """Plan + quota (api_usage). Check BEFORE choosing the universe size / history depth."""
        return self._get("api_usage")

    def time_series(self, symbols: list[str], interval="1day", outputsize=2600, adjust="all", batch=8) -> dict:
        """Returns {symbol: DataFrame[open,high,low,close,volume]}; disk-cached per symbol/interval/adjust.
        adjust: 'all' (splits+dividends, total-return style), 'splits', 'dividends', 'none'."""
        out, todo = {}, []
        for sym in symbols:
            f = self._path(sym, interval, adjust)
            if os.path.exists(f):
                out[sym] = pd.read_csv(f, index_col=0, parse_dates=True)
            else:
                todo.append(sym)
        for i in range(0, len(todo), batch):
            chunk = todo[i:i + batch]
            j = self._get("time_series", symbol=",".join(chunk), interval=interval, outputsize=outputsize,
                          adjust=adjust, order="ASC")
            if len(chunk) == 1 and "values" in j:
                j = {chunk[0]: j}
            for sym in chunk:
                d = j.get(sym, {})
                if d.get("status") == "error" or "values" not in d:
                    out[sym] = None
                    continue
                df = pd.DataFrame(d["values"])
                df["datetime"] = pd.to_datetime(df["datetime"])
                df = df.set_index("datetime").sort_index().astype(float)
                df.to_csv(self._path(sym, interval, adjust))
                json.dump({"fetched": time.strftime("%Y-%m-%dT%H:%M:%S"), "adjust": adjust, "meta": d.get("meta")},
                          open(self._path(sym, interval, adjust) + ".meta.json", "w"))
                out[sym] = df
        return out

    def corporate_actions(self, symbol) -> dict:
        return {"splits": self._get("splits", symbol=symbol), "dividends": self._get("dividends", symbol=symbol)}

    def _path(self, sym, interval, adjust):
        return os.path.join(self.dir, f"{sym}_{interval}_{adjust}.csv")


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
