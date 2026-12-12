"""Event-driven pair-portfolio simulator for ONE test window.

Timing: signal uses data through close t; fill at close t+exec_delay (>=1). Hedge ratio is frozen at
the signal-day estimate. Positions still open at the window end are force-closed at the last close.
Daily P&L is net of all modelled costs, and sum(daily pnl) == sum(trade pnl_net) by construction.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from . import hedge, stats


@dataclass
class Trade:
    pair: str
    y: str
    x: str
    dir: int            # +1 long spread (long y, short x), -1 short spread
    entry_i: int
    sh_y: float
    sh_x: float
    beta: float
    entry_z: float
    gross: float
    cost: float = 0.0
    borrow: float = 0.0
    pnl_gross: float = 0.0
    max_abs_z: float = 0.0
    exit_i: int = -1
    exit_reason: str = ""
    exit_z: float = np.nan


@dataclass
class Result:
    daily: pd.DataFrame = field(default_factory=pd.DataFrame)   # pnl, gross, net_dollar, cost
    trades: pd.DataFrame = field(default_factory=pd.DataFrame)


def _breakdown_flags(spread: pd.Series, every=5, win=120, p_thr=0.2) -> np.ndarray:
    s = spread.values
    flag = np.zeros(len(s), bool)
    cur = False
    for t in range(len(s)):
        if t >= win and (t % every == 0) and not np.isnan(s[t - win + 1:t + 1]).any():
            cur = stats.adf(s[t - win + 1:t + 1])[1] > p_thr
        flag[t] = cur
    return flag


def simulate(prices: pd.DataFrame, pairs: pd.DataFrame, cfg, test_start: int, adv: pd.DataFrame | None = None,
             fit_end: int | None = None) -> Result:
    """prices: slice = [formation window | test window]. test_start: row index where trading may begin
    (signals evaluated from here). fit_end: end of static-fit window (default test_start)."""
    assert cfg.exec_delay >= 1, "exec_delay must be >=1: same-bar fills are look-ahead"
    fit_end = test_start if fit_end is None else fit_end
    n = len(prices)
    lp = np.log(prices)
    P = prices.values
    col = {c: i for i, c in enumerate(prices.columns)}
    c = cfg.costs
    # ---- per-pair signal series (all causal) ----
    S = []
    for r in pairs.itertuples():
        h = hedge.compute(lp[r.y], lp[r.x], cfg.hedge, cfg.hedge_window, fit_end, cfg.kalman_delta)
        z = hedge.zscore(h["spread"], cfg.z_window)
        bad = np.zeros(n, bool)
        if cfg.breakdown_check:
            bad |= _breakdown_flags(h["spread"], p_thr=cfg.breakdown_p)
        if cfg.vol_exit_mult > 0:
            d = h["spread"].diff()
            bad |= (d.rolling(20).std() > cfg.vol_exit_mult * d.rolling(120).std()).fillna(False).values
        S.append(dict(name=f"{r.y}/{r.x}", y=r.y, x=r.x, iy=col[r.y], ix=col[r.x], z=z.values,
                      beta=h["beta"].values, bad=bad, sd=getattr(r, "spread_sd", np.nan)))
    sds = np.array([s["sd"] for s in S], float)
    med_sd = np.nanmedian(sds) if len(S) else np.nan

    def size_mult(s):
        if cfg.sizing == "invvol" and np.isfinite(s["sd"]) and s["sd"] > 0:
            return float(np.clip(med_sd / s["sd"], 0.5, 2.0))
        return 1.0

    base = cfg.capital * cfg.leverage / cfg.max_positions
    open_: dict[int, Trade] = {}
    pend_in: dict[int, list] = {}     # fill_i -> [(pair_idx, dir, beta, z)]
    pend_out: dict[int, list] = {}    # fill_i -> [(pair_idx, reason, z)]
    pending_exit = set()
    done: list[Trade] = []
    idx = prices.index
    rows = []

    def leg_cost(i, d, notional, a_col):
        bps = c.one_way_bps()
        if adv is not None and not np.isnan(adv.values[d - 1, a_col]) and adv.values[d - 1, a_col] > 0:
            vol_bps = np.nanstd(np.diff(np.log(P[max(0, d - 21):d, a_col]))) * 1e4
            bps += c.impact_coeff * vol_bps * np.sqrt(notional / adv.values[d - 1, a_col])
        else:
            bps += c.impact_bps
        return notional * bps / 1e4

    def close(k, t: Trade, d, reason, z):
        px, xx = P[d, S[k]["iy"]], P[d, S[k]["ix"]]
        ec = leg_cost(S[k]["iy"], d, abs(t.sh_y) * px, S[k]["iy"]) + leg_cost(S[k]["ix"], d, abs(t.sh_x) * xx, S[k]["ix"])
        t.cost += ec
        t.exit_i, t.exit_reason, t.exit_z = d, reason, z
        done.append(t)
        del open_[k]
        pending_exit.discard(k)
        return ec

    for d in range(test_start, n):
        day_cost = 0.0
        pnl = 0.0
        # 1) mark open trades (entered before d)
        for k, t in open_.items():
            s = S[k]
            m = t.sh_y * (P[d, s["iy"]] - P[d - 1, s["iy"]]) + t.sh_x * (P[d, s["ix"]] - P[d - 1, s["ix"]])
            short_val = (abs(t.sh_x) * P[d - 1, s["ix"]]) if t.dir == 1 else (abs(t.sh_y) * P[d - 1, s["iy"]])
            b = short_val * (c.borrow_bps_annual / 1e4 + c.short_div_yield_annual) / 252
            t.pnl_gross += m
            t.borrow += b
            pnl += m - b
            za = abs(s["z"][d]) if not np.isnan(s["z"][d]) else 0.0
            t.max_abs_z = max(t.max_abs_z, za)
        last = d == n - 1
        # 2) exits filling today (or forced at window end)
        for k, reason, z in pend_out.pop(d, []):
            if k in open_:
                day_cost += close(k, open_[k], d, reason, z)
        if last:
            for k in list(open_):
                day_cost += close(k, open_[k], d, "window_end", S[k]["z"][d])
        # 3) entries filling today
        for k, dr, beta, z in pend_in.pop(d, []):
            if len(open_) >= cfg.max_positions or k in open_ or last:
                continue
            s = S[k]
            short_sym = s["x"] if dr == 1 else s["y"]
            if short_sym in cfg.hard_to_borrow:
                continue
            N = base * size_mult(s) * cfg.fill_ratio
            ly, lx = N / (1 + beta), N * beta / (1 + beta)
            if adv is not None and cfg.max_participation > 0:
                ay, ax = adv.values[d - 1, s["iy"]], adv.values[d - 1, s["ix"]]
                if np.isfinite(ay) and np.isfinite(ax):
                    N = min(N, cfg.max_participation * ay * (1 + beta), cfg.max_participation * ax * (1 + beta) / beta)
                    ly, lx = N / (1 + beta), N * beta / (1 + beta)
            t = Trade(s["name"], s["y"], s["x"], dr, d, dr * ly / P[d, s["iy"]], -dr * lx / P[d, s["ix"]],
                      beta, z, N)
            t.cost += leg_cost(s["iy"], d, ly, s["iy"]) + leg_cost(s["ix"], d, lx, s["ix"])
            day_cost += t.cost
            open_[k] = t
        # 4) signals at close d
        if not last and d + cfg.exec_delay <= n - 1:
            fill = d + cfg.exec_delay
            for k, t in open_.items():
                if k in pending_exit:
                    continue
                z = S[k]["z"][d]
                reason = None
                if np.isnan(z):
                    reason = "no_signal"
                elif abs(z) >= cfg.stop_z and np.sign(z) == -t.dir:
                    reason = "stop"
                elif t.dir * z >= -cfg.exit_z:
                    reason = "revert"
                elif d - t.entry_i >= cfg.max_hold:
                    reason = "max_hold"
                elif S[k]["bad"][d]:
                    reason = "breakdown"
                if reason:
                    pend_out.setdefault(fill, []).append((k, reason, z))
                    pending_exit.add(k)
            queued = {kk for L in pend_in.values() for kk, *_ in L}
            room = cfg.max_positions - len(open_) - len(queued)
            cands = []
            for k, s in enumerate(S):
                z = s["z"][d]
                if k in open_ or k in queued or np.isnan(z) or s["bad"][d] or np.isnan(s["beta"][d]) or s["beta"][d] <= 0:
                    continue
                if cfg.entry_z <= abs(z) < cfg.stop_z:
                    cands.append((abs(z), k, -int(np.sign(z)), float(s["beta"][d]), z))
            for _, k, dr, beta, z in sorted(cands, reverse=True)[:max(room, 0)]:
                pend_in.setdefault(fill, []).append((k, dr, beta, z))
        # day record: realised through close d
        gross = sum(abs(t.sh_y) * P[d, S[t_k]["iy"]] + abs(t.sh_x) * P[d, S[t_k]["ix"]] for t_k, t in open_.items())
        netd = sum(t.sh_y * P[d, S[t_k]["iy"]] + t.sh_x * P[d, S[t_k]["ix"]] for t_k, t in open_.items())
        rows.append((idx[d], pnl - day_cost, gross, netd, day_cost))
    daily = pd.DataFrame(rows, columns=["date", "pnl", "gross", "net_dollar", "cost"]).set_index("date")
    tr = pd.DataFrame([{
        "pair": t.pair, "y": t.y, "x": t.x, "dir": t.dir, "entry_date": idx[t.entry_i], "exit_date": idx[t.exit_i],
        "hold_days": t.exit_i - t.entry_i, "gross": t.gross, "beta": t.beta, "entry_z": t.entry_z,
        "exit_z": t.exit_z, "max_abs_z": t.max_abs_z, "exit_reason": t.exit_reason,
        "pnl_gross": t.pnl_gross, "cost": t.cost, "borrow": t.borrow,
        "pnl_net": t.pnl_gross - t.cost - t.borrow} for t in done])
    return Result(daily, tr)
