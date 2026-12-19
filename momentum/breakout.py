"""S72 Keltner + ADX, S76 Keltner + Volume + Regime, S77 Donchian + Variance-Ratio + Regime and S78 Bollinger +
Regime (4h, long + short). Specs: strategies/S72_*, S76_*, S77_*, S78_*_STRATEGY.md (their Pine
code is the authority). Shared body: reversal entries at the candle close sized to risk 1% of equity to a 2xATR(14)
stop (capped at 98% of equity), exits only by a stop that trails 4xATR(14) behind the best price since entry.
Paper simulation only: nothing here can place an order."""
from __future__ import annotations

import dataclasses as dc
import math

import numpy as np
import pandas as pd

from . import pine as P
from .cm6 import TF_MS


@dc.dataclass
class Params:
    risk: float = 0.01
    cap: float = 0.98
    stop_mult: float = 2.0
    trail_mult: float = 4.0
    fee_rate: float = 0.0005
    slippage_bps: float = 0.0
    qty_step: float = 0.0             # 0 = unrounded, as the Pine backtest
    min_qty: float = 0.0


def signals(df: pd.DataFrame, kind: str) -> pd.DataFrame:
    h, l, c, v = (df[x].to_numpy(dtype=float) for x in ("high", "low", "close", "volume"))
    tr = P.tr(h, l, c)
    a = P.rma(tr, 14)
    e, s = P.ema(c, 200), P.sma(c, 1200)
    vol_rank = P.percentrank(P.stdev(P.roc(c, 1), 180), 2190)
    calm = vol_rank <= 60
    out = df[["ts", "open", "high", "low", "close", "volume"]].copy()
    if kind == "s77":
        up, dn = P.shift(P.highest(h, 20), 1), P.shift(P.lowest(l, 20), 1)
        with np.errstate(divide="ignore", invalid="ignore"):
            r1, r6 = np.log(c / P.shift(c, 1)), np.log(c / P.shift(c, 6))
            vr = P.stdev(r6, 360) ** 2 / (6 * P.stdev(r1, 360) ** 2)
        base = (vr < 1) & calm
        long_ = base & (c > up) & (c > e)
        short = base & (c < dn) & (c < e) & (c < s)
        out["band_up"], out["band_dn"], out["vr"] = up, dn, vr
    elif kind == "s76":
        mid, a10 = P.ema(c, 20), P.rma(tr, 10)
        ku, kl = mid + 2.0 * a10, mid - 2.0 * a10
        with np.errstate(divide="ignore", invalid="ignore"):
            rvol = v / P.shift(P.sma(v, 20), 1)
        base = (rvol > 1.5) & calm
        long_ = base & (c > ku) & (P.shift(c, 1) <= P.shift(ku, 1)) & (c > e)
        short = base & (c < kl) & (P.shift(c, 1) >= P.shift(kl, 1)) & (c < e) & (c < s)
        out["band_up"], out["band_dn"], out["rvol"] = ku, kl, rvol
    elif kind == "s72":
        mid, a10 = P.ema(c, 20), P.rma(tr, 10)
        ku, kl = mid + 2.5 * a10, mid - 2.5 * a10
        adx_prev = P.shift(adx(h, l, c, 14), 1)
        sq = adx_prev < 30
        long_ = sq & (c > ku) & (P.shift(c, 1) <= P.shift(ku, 1)) & (c > e)
        short = sq & (c < kl) & (P.shift(c, 1) >= P.shift(kl, 1)) & (c < e)
        out["band_up"], out["band_dn"], out["adx_prev"] = ku, kl, adx_prev
    elif kind == "s78":
        mid, sd = P.sma(c, 20), P.stdev(c, 20)
        bu, bl = mid + 2.5 * sd, mid - 2.5 * sd
        long_ = calm & (c > bu) & (P.shift(c, 1) <= P.shift(bu, 1)) & (c > e)
        short = calm & (c < bl) & (P.shift(c, 1) >= P.shift(bl, 1)) & (c < e) & (c < s)
        out["band_up"], out["band_dn"] = bu, bl
    else:
        raise ValueError(kind)
    out["atr"], out["ema200"], out["sma1200"], out["vol_rank"], out["calm"] = a, e, s, vol_rank, calm
    out["long"], out["short"] = long_, short
    # s72 uses no volatility rank or SMA 1200 (its Pine computes them but never reads them)
    out["ready"] = ~np.isnan(a) & ~np.isnan(e) if kind == "s72" else ~np.isnan(vol_rank) & ~np.isnan(s) & ~np.isnan(a)
    return out


def adx(h, l, c, n=14):
    """Pine ta.dmi(n, n) ADX. Pine ta.tr is na on the first bar, so the smoothing seeds from bar 1."""
    tr = P.tr(h, l, c)
    tr[0] = np.nan
    up, dn = h - P.shift(h, 1), P.shift(l, 1) - l
    pdm = np.where((up > dn) & (up > 0), up, 0.0)
    mdm = np.where((dn > up) & (dn > 0), dn, 0.0)
    pdm[0] = mdm[0] = np.nan
    t, pp, mm = P.rma(tr, n), P.rma(pdm, n), P.rma(mdm, n)
    with np.errstate(divide="ignore", invalid="ignore"):
        pi, mi = 100 * pp / t, 100 * mm / t
        tot = pi + mi
        dx = np.abs(pi - mi) / np.where(tot == 0, 1, tot)
    return 100 * P.rma(dx, n)


@dc.dataclass
class Account:
    cash: float
    qty: float = 0.0
    entry_px: float = 0.0
    entry_ts: int | None = None
    long_stop: float | None = None
    short_stop: float | None = None
    best_high: float | None = None
    best_low: float | None = None
    fees: float = 0.0
    funding: float = 0.0
    trade_fees: float = 0.0
    trade_funding: float = 0.0

    def equity(self, px):
        return self.cash + self.qty * (px - self.entry_px)


def step(acct: Account, bar: dict, p: Params, trades: list, funding_events=()) -> str:
    """One completed candle in Pine order: the resting stop (set at an earlier close) is checked against this
    candle's prices first, then the script runs at the close (entries/reversals, else trail update)."""
    close_ts = int(bar["ts"]) + TF_MS
    o, h, l, c, a = (float(bar[k]) for k in ("open", "high", "low", "close", "atr"))
    sl = p.slippage_bps / 1e4
    for _, rate in funding_events:        # shortcut: settled against the position held at the candle open
        if acct.qty:
            pay = acct.qty * c * rate
            acct.cash -= pay
            acct.funding += pay
            acct.trade_funding += pay

    def close_pos(px, reason, ts):
        pnl = acct.qty * (px - acct.entry_px)
        fee = abs(acct.qty) * px * p.fee_rate
        acct.cash += pnl - fee
        acct.fees += fee
        trades.append({"side": "long" if acct.qty > 0 else "short", "qty": abs(acct.qty), "entry_ts": acct.entry_ts,
                       "entry_px": acct.entry_px, "exit_ts": ts, "exit_px": px, "reason": reason,
                       "fees": acct.trade_fees + fee, "funding": acct.trade_funding,
                       "net_pnl": pnl - acct.trade_fees - fee - acct.trade_funding})
        acct.qty, acct.entry_px, acct.entry_ts, acct.trade_fees, acct.trade_funding = 0.0, 0.0, None, 0.0, 0.0

    actions = []
    if acct.qty > 0 and acct.long_stop is not None and l <= acct.long_stop:
        close_pos(min(o, acct.long_stop) * (1 - sl), "stop_gap_open" if o <= acct.long_stop else "stop", close_ts)
        actions.append("stop_long")
    elif acct.qty < 0 and acct.short_stop is not None and h >= acct.short_stop:
        close_pos(max(o, acct.short_stop) * (1 + sl), "stop_gap_open" if o >= acct.short_stop else "stop", close_ts)
        actions.append("stop_short")
    if not bar["ready"] or math.isnan(a):
        return "+".join(actions) or "warming_up"

    eq = acct.equity(c)
    q = min(max(eq, 0) * p.risk / (p.stop_mult * a), max(eq, 0) * p.cap / c)
    if p.qty_step:
        q = math.floor(q / p.qty_step + 1e-9) * p.qty_step
    ok = q > 0 and q >= p.min_qty

    def enter(sign):
        if acct.qty:
            close_pos(c * (1 + sl if acct.qty < 0 else 1 - sl), "reversal", close_ts)
            actions.append("reverse")
        px = c * (1 + sl * sign)
        fee = q * px * p.fee_rate
        acct.cash -= fee
        acct.fees += fee
        acct.qty, acct.entry_px, acct.entry_ts, acct.trade_fees, acct.trade_funding = sign * q, px, close_ts, fee, 0.0

    if bar["long"] and acct.qty <= 0 and ok:
        enter(+1)
        acct.long_stop, acct.best_high = c - p.stop_mult * a, h
        actions.append("enter_long")
    elif bar["short"] and acct.qty >= 0 and ok:
        enter(-1)
        acct.short_stop, acct.best_low = c + p.stop_mult * a, l
        actions.append("enter_short")
    else:
        if acct.qty > 0:
            acct.best_high = max(acct.best_high, h)
            acct.long_stop = max(acct.long_stop, acct.best_high - p.trail_mult * a)
        if acct.qty < 0:
            acct.best_low = min(acct.best_low, l)
            acct.short_stop = min(acct.short_stop, acct.best_low + p.trail_mult * a)
    return "+".join(actions)


def fields(bar: dict) -> dict:
    r = lambda x, n=2: None if x is None or (isinstance(x, float) and np.isnan(x)) else round(float(x), n)
    return {"high": r(bar["high"], 6), "low": r(bar["low"], 6), "band_up": r(bar["band_up"], 6), "band_dn": r(bar["band_dn"], 6),
            "ema200": r(bar["ema200"], 6), "sma1200": r(bar["sma1200"], 6), "atr": r(bar["atr"], 6),
            "vol_rank": r(bar["vol_rank"]), "vr": r(bar.get("vr"), 3), "rvol": r(bar.get("rvol"), 2),
            "adx_prev": r(bar.get("adx_prev")),
            "long_signal": bool(bar["long"]), "short_signal": bool(bar["short"])}


def run(sig: pd.DataFrame, acct: Account, p: Params, start_close_ts: int, end_close_ts: int, funding=None):
    """Replay candles whose close time is in (start_close_ts, end_close_ts]. funding: list of (ts, rate)."""
    trades, rows, curve = [], [], []
    funding = sorted(funding or [])
    fi = 0
    for bar in sig.to_dict("records"):
        ct = int(bar["ts"]) + TF_MS
        if ct <= start_close_ts:
            continue
        if ct > end_close_ts:
            break
        while fi < len(funding) and funding[fi][0] <= int(bar["ts"]):
            fi += 1
        ev = []
        while fi < len(funding) and funding[fi][0] <= ct:
            ev.append(funding[fi])
            fi += 1
        pos_before = acct.qty
        act = step(acct, bar, p, trades, ev)
        curve.append((ct, acct.equity(float(bar["close"]))))
        rows.append({"open_ts": int(bar["ts"]), "close_ts": ct, "open_px": float(bar["open"]), "close": float(bar["close"]),
                     **fields(bar), "position_before": pos_before, "action": act,
                     "long_stop": acct.long_stop if acct.qty > 0 else None,
                     "short_stop": acct.short_stop if acct.qty < 0 else None, "equity": curve[-1][1]})
    return trades, rows, curve
