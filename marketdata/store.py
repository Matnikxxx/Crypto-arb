"""On-disk datasets with provenance. One independent root per strategy: data/<strategy>/ ."""
from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime, timezone

import pandas as pd

STRATEGIES = ("statarb", "xarb")


def _safe(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", s).strip("-") or "x"


class DatasetStore:
    def __init__(self, strategy: str, root="data"):
        if strategy not in STRATEGIES:
            raise ValueError(f"unknown strategy {strategy!r}; expected one of {STRATEGIES}")
        self.strategy = strategy
        self.base = os.path.abspath(os.path.join(root, strategy))
        self.meta_dir = os.path.abspath(os.path.join(root, "_meta"))        # provider-level (quota ledger), shared
        os.makedirs(self.base, exist_ok=True)

    # identifiers are consistent everywhere: SYMBOL@MIC (or exchange, or ANY)
    @staticmethod
    def sid(symbol, mic=None, exchange=None) -> str:
        return f"{symbol.upper()}@{(mic or exchange or 'ANY').upper()}"

    def path(self, kind, symbol, mic, exchange, interval, adjust) -> str:
        name = f"{_safe(symbol.upper())}__{_safe((mic or exchange or 'ANY').upper())}__{interval}__{adjust}.csv"
        p = os.path.abspath(os.path.join(self.base, kind, name))
        assert p.startswith(self.base + os.sep), "path escapes dataset root"
        return p

    def exists(self, *a):
        return os.path.exists(self.path(*a))

    def load(self, *a):
        p = self.path(*a)
        if not os.path.exists(p):
            return None, None
        df = pd.read_csv(p, index_col=0, parse_dates=True)
        if df.index.name == "datetime" and a[4] != "1day" and a[4] != "1week" and a[4] != "1month":
            df.index = pd.to_datetime(df.index, utc=True)
        meta = json.load(open(p + ".meta.json"))
        return df, meta

    def save(self, kind, c, df, *, symbol, mic, exchange, extra=None) -> dict:
        p = self.path(kind, symbol, mic, exchange, c.interval, c.adjust)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        df.to_csv(p, date_format="%Y-%m-%dT%H:%M:%S%z" if c.interval not in ("1day", "1week", "1month") else "%Y-%m-%d")
        meta = {"provider": "twelvedata", "strategy": self.strategy, "symbol": symbol.upper(), "mic_code": mic,
                "exchange": c.exchange or exchange, "id": self.sid(symbol, mic, c.exchange or exchange),
                "interval": c.interval, "adjust": c.adjust, "currency": c.currency, "exchange_timezone": c.exchange_timezone,
                "tz_stored": c.tz_stored, "retrieved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "request_params": {k: v for k, v in c.params.items() if v is not None}, "n_rows": len(df),
                "first": str(df.index.min()) if len(df) else None, "last": str(df.index.max()) if len(df) else None,
                "sha256": hashlib.sha256(open(p, "rb").read()).hexdigest(), **(extra or {})}
        json.dump(meta, open(p + ".meta.json", "w"), indent=1)
        return meta

    # ---- availability cache (negative results too, so failed symbols are never re-probed) ----
    @property
    def avail_path(self):
        return os.path.join(self.base, "availability.json")

    def availability(self) -> dict:
        return json.load(open(self.avail_path)) if os.path.exists(self.avail_path) else {}

    def set_availability(self, sid, ok, reason=""):
        a = self.availability()
        a[sid] = {"available": ok, "reason": reason, "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        json.dump(a, open(self.avail_path, "w"), indent=1)

    def load_panels(self, interval="1day", adjust="all", kind="daily"):
        """-> (close, volume) DataFrames keyed by symbol. No filling: gaps stay NaN."""
        cl, vo = {}, {}
        d = os.path.join(self.base, kind)
        for f in sorted(os.listdir(d)) if os.path.isdir(d) else []:
            if f.endswith(f"__{interval}__{adjust}.csv"):
                df = pd.read_csv(os.path.join(d, f), index_col=0, parse_dates=True)
                cl[f.split("__")[0]], vo[f.split("__")[0]] = df["close"], df["volume"]
        return pd.DataFrame(cl).sort_index(), pd.DataFrame(vo).sort_index()
