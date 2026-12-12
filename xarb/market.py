"""Sessions, FX alignment, order-book consumption, fees."""
from __future__ import annotations

import dataclasses as dc
from datetime import datetime, time, timezone
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd


def session_utc(inst, day) -> tuple[pd.Timestamp, pd.Timestamp]:
    z = ZoneInfo(inst.tz)
    d = pd.Timestamp(day).date()
    o = datetime.combine(d, time.fromisoformat(inst.open), z).astimezone(timezone.utc)
    c = datetime.combine(d, time.fromisoformat(inst.close), z).astimezone(timezone.utc)
    return pd.Timestamp(o), pd.Timestamp(c)


def open_mask(inst, index: pd.DatetimeIndex) -> np.ndarray:
    """True where the venue is open (local-session; no holiday calendar -> flag as limitation)."""
    out = np.zeros(len(index), bool)
    days = index.normalize().unique()
    for d in days:
        o, c = session_utc(inst, d)
        out |= (index >= o) & (index < c)
    return out


def asof_fx(fx: pd.Series, ts: pd.DatetimeIndex, max_age: pd.Timedelta):
    """Timestamp-aligned FX (backward as-of). Returns (rate, ok) — rate NaN/ok False when too old."""
    left = pd.DataFrame({"ts": ts})
    right = pd.DataFrame({"ts": fx.index, "rate": fx.values, "fxts": fx.index})
    m = pd.merge_asof(left, right, on="ts", direction="backward")
    ok = ((m["ts"] - m["fxts"]) <= max_age).values
    return m["rate"].values, ok


def consume(px: np.ndarray, sz: np.ndarray, qty: float, limit: float | None, side: str):
    """Walk book levels (best first). side 'buy' consumes asks (<= limit); 'sell' consumes bids (>= limit).
    Returns (filled, vwap). Never assumes unlimited liquidity."""
    filled = cost = 0.0
    for p, s in zip(px, sz):
        if not np.isfinite(p) or not np.isfinite(s) or s <= 0:
            continue
        if limit is not None and ((side == "buy" and p > limit) or (side == "sell" and p < limit)):
            break
        take = min(s, qty - filled)
        filled += take
        cost += take * p
        if filled >= qty - 1e-12:
            break
    return filled, (cost / filled if filled > 0 else np.nan)


@dc.dataclass(frozen=True)
class VenueFees:
    """Per-venue, modelled separately (§3.3). bps of notional in the venue's currency."""
    exchange_fee_bps: float = 0.3
    commission_bps: float = 0.5
    min_commission: float = 0.0
    buy_tax_bps: float = 0.0         # e.g. UK stamp duty on purchases (verify rate per instrument)
    sell_tax_bps: float = 0.0
    borrow_bps_annual: float = 50.0  # if shorting at this venue

    def trade_cost(self, notional: float, side: str) -> float:
        c = max(notional * (self.exchange_fee_bps + self.commission_bps) / 1e4, self.min_commission)
        t = self.buy_tax_bps if side == "buy" else self.sell_tax_bps
        return c + notional * t / 1e4
