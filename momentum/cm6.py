"""Consensus Momentum v6 (4h): strategies/CONSENSUS_MOMENTUM_V6_STRATEGY.md. The Pine source in that file is the
authority; names below follow it. Paper simulation only: no orders are sent anywhere."""
from __future__ import annotations

import dataclasses as dc
import math

import numpy as np
import pandas as pd

from . import pine as P

TF_MS = 4 * 3_600_000


@dc.dataclass
class Params:
    k: int = 6
    rank_days: int = 180
    lo: float = 0.40
    hi: float = 0.70
    seuil: float = 0.50
    levier: float = 1.0
    short_on: bool = True
    s_hi: float = 60
    s_lo: float = 40
    s_max: int = 60
    s_lev: float = 1.0
    fee_rate: float = 0.0005          # 0.05% per side (Pine commission_value=0.05 percent)
    slippage_bps: float = 0.0         # Pine fills exactly at the close; forward test adds a little
    qty_step: float = 0.001           # Pine rounds qty down to 0.001; forward test uses the exchange lot step
    min_qty: float = 0.0


def signals(df: pd.DataFrame, p: Params = Params()) -> pd.DataFrame:
    """df: ts (bar open, ms), open, high, low, close, volume; contiguous completed 4h bars, oldest first.
    Returns df with raw, on, r14, short_in, short_out and the intermediate score/tsm."""
    k, N = p.k, p.rank_days * p.k
    o, h, l, c, v = (df[x].to_numpy(dtype=float) for x in ("open", "high", "low", "close", "volume"))
    hlc3 = (h + l + c) / 3

    def stoch(n):
        lo_, hi_ = P.lowest(l, n), P.highest(h, n)
        with np.errstate(divide="ignore", invalid="ignore"):
            return (c - lo_) / (hi_ - lo_)

    f = {}
    f[1] = P.cci(hlc3, 20 * k)
    _, st_dir = P.supertrend(h, l, c, 3.0, 10 * k)
    s2 = np.where(st_dir < 0, 1.0, 0.0)
    f[3] = stoch(100 * k)
    bb_mid, bb_sd = P.sma(c, 20 * k), P.stdev(c, 20 * k)
    with np.errstate(divide="ignore", invalid="ignore"):
        f[4] = (c - (bb_mid - 2 * bb_sd)) / (4 * bb_sd)
    f[5] = c / P.sma(c, 20 * k) - 1
    f[6] = P.rsi(c, 14 * k)
    f[7] = P.roc(c, 30 * k)
    f[8] = (P.ema(c, 12 * k) - P.ema(c, 26 * k)) / c
    f[9] = c / P.highest(c, 365 * k) - 1
    f[10] = P.roc(c, 1 * k)
    f[11] = stoch(55 * k)
    f[12] = c / P.sma(c, 50 * k) - 1
    sma20 = P.sma(c, 20 * k)
    f[13] = sma20 / P.shift(sma20, 5 * k) - 1
    f[14] = stoch(20 * k)
    f[15] = stoch(14 * k)
    ob = P.obv(c, v)
    with np.errstate(divide="ignore", invalid="ignore"):
        f[16] = (ob - P.shift(ob, 20 * k)) / P.rsum(v, 20 * k)
    f[17] = P.roc(c, 90 * k)
    f[18] = P.roc(c, 5 * k)
    f[19] = c / P.sma(c, 100 * k) - 1
    f[20] = c / P.sma(c, 10 * k) - 1
    upd = np.where(c > P.shift(c, k), 1.0, 0.0)
    f[21] = P.rsum(upd, 20 * k) / (20 * k)
    f[22] = P.mfi(hlc3, v, 14 * k)
    with np.errstate(divide="ignore", invalid="ignore"):
        f[23] = np.abs(c - P.shift(c, 30 * k)) / P.rsum(np.abs(P.change(c)), 30 * k)
    f[24] = P.roc(c, 20 * k)

    score = sum(P.percentrank(f[i], N) for i in sorted(f)) / 100.0      # 23 ranked features (no f2)
    score = (score + s2) / 24.0
    rocs = [P.roc(c, d * k) for d in (10, 20, 30, 60, 90, 180, 365)]
    tsm = sum(np.where(r > 0, 1.0, 0.0) for r in rocs) / 7.0
    raw = np.clip((score - p.lo) / (p.hi - p.lo), 0.0, 1.0) * tsm
    on = ~np.isnan(raw) & (raw >= p.seuil)

    sma50d, sma200d = P.sma(c, 50 * k), P.sma(c, 200 * k)
    bear = (c < sma200d) & (sma200d < P.shift(sma200d, 20 * k))
    r14 = P.rsi(c, 14)
    short_in = p.short_on & bear & (c < sma50d) & (r14 > p.s_hi)
    short_out = r14 < p.s_lo
    out = df[["ts", "open", "high", "low", "close", "volume"]].copy()
    out["score"], out["tsm"], out["raw"], out["on"] = score, tsm, raw, on
    out["r14"], out["bear"], out["short_in"], out["short_out"] = r14, bear, short_in, short_out
    out["ready"] = ~np.isnan(raw) & ~np.isnan(r14) & ~np.isnan(sma200d)
    return out


@dc.dataclass
class Account:
    """One coin's paper account. qty > 0 long, < 0 short. cash = realised equity (fees and funding included)."""
    cash: float
    qty: float = 0.0
    entry_px: float = 0.0
    entry_ts: int | None = None
    in_short: bool = False
    nb: int = 0
    fees: float = 0.0
    funding: float = 0.0
    trade_fees: float = 0.0
    trade_funding: float = 0.0

    def equity(self, px):
        return self.cash + self.qty * (px - self.entry_px)

    def to_dict(self):
        return dc.asdict(self)


def _floor(x, step):
    return math.floor(x / step + 1e-9) * step


def step(acct: Account, bar: dict, p: Params, trades: list, funding_events=()) -> str:
    """Apply one completed candle (Pine rules, orders filled at this candle's close). funding_events: [(ts, rate)]
    settled at times in (bar open, bar close]; the position held before this bar's orders pays/receives them.
    Returns the action taken ('' if none)."""
    close_ts = int(bar["ts"]) + TF_MS
    px = float(bar["close"])
    for _, rate in funding_events:
        if acct.qty:
            pay = acct.qty * px * rate                     # longs pay positive funding, shorts receive it
            acct.cash -= pay
            acct.funding += pay
            acct.trade_funding += pay
    if not bar["ready"]:
        return "warming_up"

    def fill(side):
        s = p.slippage_bps / 1e4
        return px * (1 + s) if side == "buy" else px * (1 - s)

    def close_pos(reason):
        side = "sell" if acct.qty > 0 else "buy"
        f = fill(side)
        pnl = acct.qty * (f - acct.entry_px)
        fee = abs(acct.qty) * f * p.fee_rate
        acct.cash += pnl - fee
        acct.fees += fee
        trades.append({"side": "long" if acct.qty > 0 else "short", "qty": abs(acct.qty), "entry_ts": acct.entry_ts,
                       "entry_px": acct.entry_px, "exit_ts": close_ts, "exit_px": f, "reason": reason,
                       "fees": acct.trade_fees + fee, "funding": acct.trade_funding,
                       "net_pnl": pnl - acct.trade_fees - fee - acct.trade_funding})
        acct.qty, acct.entry_px, acct.entry_ts, acct.trade_fees, acct.trade_funding = 0.0, 0.0, None, 0.0, 0.0

    def open_pos(sign, qty):
        f = fill("buy" if sign > 0 else "sell")
        fee = qty * f * p.fee_rate
        acct.cash -= fee
        acct.fees += fee
        acct.qty, acct.entry_px, acct.entry_ts, acct.trade_fees, acct.trade_funding = sign * qty, f, close_ts, fee, 0.0

    eq = acct.equity(px)                                   # strategy.equity: includes open profit at this close
    tq = _floor(max(eq, 0) * p.levier / px, p.qty_step)
    sq = _floor(max(eq, 0) * p.s_lev / px, p.qty_step)
    action = ""
    if bar["on"]:
        if acct.qty <= 0 and tq > 0 and tq >= p.min_qty:
            if acct.qty < 0:
                close_pos("reversal_to_long")
                action = "close_short+"
            open_pos(+1, tq)
            action += "enter_long"
        acct.in_short = False
    else:
        if acct.qty > 0:
            close_pos("trend_exit")
            action = "exit_long"
        elif acct.in_short:
            acct.nb += 1
            if bar["short_out"] or acct.nb >= p.s_max:
                close_pos("rsi_below_40" if bar["short_out"] else "max_60_candles")
                acct.in_short = False
                action = "cover_short"
        elif acct.qty == 0 and p.short_on and bar["short_in"] and sq > 0 and sq >= p.min_qty:
            open_pos(-1, sq)
            acct.in_short, acct.nb = True, 0
            action = "enter_short"
    return action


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
            fi += 1                                           # settled before this bar: belongs to earlier bars
        ev = []
        while fi < len(funding) and funding[fi][0] <= ct:
            ev.append(funding[fi])
            fi += 1
        pos_before = acct.qty
        act = step(acct, bar, p, trades, ev)
        curve.append((ct, acct.equity(float(bar["close"]))))
        rows.append({"open_ts": int(bar["ts"]), "close_ts": ct, "close": float(bar["close"]),
                     "raw": None if np.isnan(bar["raw"]) else round(float(bar["raw"]), 4), "on": bool(bar["on"]),
                     "r14": None if np.isnan(bar["r14"]) else round(float(bar["r14"]), 2),
                     "bear_regime": bool(bar["bear"]), "short_in": bool(bar["short_in"]),
                     "position_before": pos_before, "action": act, "equity": curve[-1][1]})
    return trades, rows, curve


def stats(trades, curve, start_equity):
    eq = np.array([e for _, e in curve]) if curve else np.array([start_equity])
    peak = np.maximum.accumulate(np.concatenate([[start_equity], eq]))
    dd = (np.concatenate([[start_equity], eq]) / peak - 1).min()
    wins = [t for t in trades if t["net_pnl"] > 0]
    return {"start_equity": start_equity, "end_equity": float(eq[-1]), "return": float(eq[-1] / start_equity - 1),
            "trades": len(trades), "win_rate": len(wins) / len(trades) if trades else None, "max_drawdown": float(dd),
            "fees": sum(t["fees"] for t in trades), "funding": sum(t["funding"] for t in trades)}
