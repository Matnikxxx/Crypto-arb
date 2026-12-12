"""Discrepancy detection, classification (A-D) and two-leg execution simulation.

Conventions: venue A = base currency (quote ccy of results); B converted to A ccy with timestamp-aligned
FX (units of A-ccy per 1 B-ccy). Quantities are in A-instrument units; B units = qA * ratioA / ratioB.
Bars are the time resolution: a leg can never fill before the bar AFTER the signal (>=1 bar delay),
so sub-bar (HFT) opportunities are NOT representable — results are conservative on speed, not proof of live fills.
"""
from __future__ import annotations

import dataclasses as dc
import hashlib
import json
import math

import numpy as np
import pandas as pd

from . import market
from .instruments import Rel, relationship, transferable
from .market import VenueFees

L = 5


@dc.dataclass(frozen=True)
class XConfig:
    trade_size_usd: float = 50_000
    detect_min_bps: float = 1.0
    min_net_bps: float = 1.0           # top-of-book net (after modelled fees) needed to attempt
    max_quote_age_s: float = 30.0
    max_fx_age_s: float = 60.0
    min_top_size_frac: float = 0.2     # displayed top size / required qty on both legs
    delay_ms_a: float = 500.0
    delay_ms_b: float = 1500.0
    leg_order: str = "parallel"        # parallel | buy_first | sell_first
    limit_slip_bps: float = 3.0
    p_reject: float = 0.0
    liquidity_haircut: float = 1.0     # fraction of displayed size really available
    mode: str = "prefunded"            # prefunded | simultaneous
    pool_usd: float = 250_000          # per venue (half cash, half inventory) in prefunded mode
    short_margin: float = 0.5
    transfer_days: float = 2.0         # simultaneous: days borrowed until shares are moved
    transfer_bps: float = 5.0
    conversion_fee_per_share: float = 0.0
    depositary_fee_annual_per_share: float = 0.0
    fx_bps: float = 2.0
    fees_a: VenueFees = dc.field(default_factory=lambda: VenueFees(0.3, 0.5, 0.0, 0.0, 0.0, 40.0))
    fees_b: VenueFees = dc.field(default_factory=lambda: VenueFees(0.45, 0.5, 0.0, 50.0, 0.0, 60.0))
    unwind_delay_s: float = 30.0
    stuck_penalty_bps: float = 25.0
    cooldown_bars: int = 6
    session_hours_utc: tuple | None = None
    cost_mult: float = 1.0
    seed: int = 0

    def replace(self, **kw):
        return dc.replace(self, **kw)

    def to_dict(self):
        return dc.asdict(self)

    def hash(self):
        return hashlib.sha1(json.dumps(self.to_dict(), sort_keys=True, default=str).encode()).hexdigest()[:10]


def data_mode(df: pd.DataFrame) -> str:
    if {"ask_px2", "ask_sz2", "bid_px2", "bid_sz2"} <= set(df.columns):
        return "depth"
    if {"ask_sz1", "bid_sz1"} <= set(df.columns):
        return "top"
    return "quotes_only"


class Market:
    """Pre-computed, aligned arrays for one A/B pair."""

    def __init__(self, d: dict, assumed_top_size: float = 100.0):
        self.A_inst, self.B_inst = d["instruments"]
        self.rel = relationship(self.A_inst, self.B_inst)
        self.idx = d["grid"]
        self.step = d["step_s"]
        order = ["quotes_only", "top", "depth"]
        self.mode = min((data_mode(d["A"]), data_mode(d["B"])), key=order.index)
        self.rb = self.A_inst.ratio / self.B_inst.ratio     # B units per A unit
        ts = self.idx
        self.fx, self.fx_ok = market.asof_fx(d["fx"], ts, pd.Timedelta(seconds=10 ** 9))
        self.fx_age = np.zeros(len(ts))
        fxs = d["fx"].index.values
        pos = np.searchsorted(fxs, ts.values, side="right") - 1
        self.fx_age = np.where(pos >= 0, (ts.values - fxs[np.clip(pos, 0, None)]) / np.timedelta64(1, "s"), np.inf)
        self.open_a, self.open_b = market.open_mask(self.A_inst, ts), market.open_mask(self.B_inst, ts)
        self.V = {}
        for k in ("A", "B"):
            df = d[k]
            n = len(df)
            lv = L if self.mode == "depth" else 1
            pa = np.column_stack([df[f"ask_px{l}"].values for l in range(1, lv + 1)])
            pb = np.column_stack([df[f"bid_px{l}"].values for l in range(1, lv + 1)])
            if self.mode == "quotes_only":
                sa = sb = np.full((n, 1), assumed_top_size)
            else:
                sa = np.column_stack([df[f"ask_sz{l}"].values for l in range(1, lv + 1)])
                sb = np.column_stack([df[f"bid_sz{l}"].values for l in range(1, lv + 1)])
            self.V[k] = dict(ask_px=pa, ask_sz=sa, bid_px=pb, bid_sz=sb,
                             age=df["age_s"].values if "age_s" in df else np.zeros(n))
        a, b = self.V["A"], self.V["B"]
        self.askA, self.bidA = a["ask_px"][:, 0], a["bid_px"][:, 0]
        # B price converted to A ccy per ONE A-instrument unit: P_eq = (R_A/R_B) * P_B * FX
        self.askBe, self.bidBe = b["ask_px"][:, 0] * self.fx * self.rb, b["bid_px"][:, 0] * self.fx * self.rb
        self.truth = d.get("truth")


def bars(ms, step):
    return max(1, math.ceil(ms / 1000.0 / step))


def est_cost_bps(cfg: XConfig, d: int) -> float:
    """Top-of-book fee estimate (bps of notional) for detection screening. d=1: buy A sell B."""
    fb, fs = (cfg.fees_a, cfg.fees_b) if d == 1 else (cfg.fees_b, cfg.fees_a)
    c = fb.exchange_fee_bps + fb.commission_bps + fb.buy_tax_bps + fs.exchange_fee_bps + fs.commission_bps + fs.sell_tax_bps
    if cfg.mode == "simultaneous":
        c += cfg.fx_bps + cfg.transfer_bps + fs.borrow_bps_annual * cfg.transfer_days / 365
    else:
        c += (cfg.fx_bps + cfg.transfer_bps) / 2
    return c * cfg.cost_mult


def run(M: Market, cfg: XConfig, i0: int, i1: int, capital_check=True) -> dict:
    rng = np.random.default_rng(cfg.seed)
    idx, step = M.idx, M.step
    sl = slice(i0, i1)
    n = len(idx)
    ageA, ageB = M.V["A"]["age"], M.V["B"]["age"]
    ok_session = np.ones(n, bool)
    if cfg.session_hours_utc:
        h = idx.hour + idx.minute / 60
        ok_session = (h >= cfg.session_hours_utc[0]) & (h < cfg.session_hours_utc[1])
    both_open = M.open_a & M.open_b
    fresh = (ageA <= cfg.max_quote_age_s) & (ageB <= cfg.max_quote_age_s)
    fx_ok = M.fx_age <= cfg.max_fx_age_s
    qreq_a = cfg.trade_size_usd / M.askA
    res = {}
    for d in (1, -1):
        buy, sell = (M.askA, M.bidBe) if d == 1 else (M.askBe, M.bidA)
        gross = (sell - buy) / buy * 1e4
        res[d] = dict(gross=gross, net_top=gross - est_cost_bps(cfg, d))
    # top size check (A units)
    szA_ask, szA_bid = M.V["A"]["ask_sz"][:, 0], M.V["A"]["bid_sz"][:, 0]
    szB_ask, szB_bid = M.V["B"]["ask_sz"][:, 0] / M.rb, M.V["B"]["bid_sz"][:, 0] / M.rb
    top_ok = {1: (np.minimum(szA_ask, szB_bid) >= cfg.min_top_size_frac * qreq_a * cfg.liquidity_haircut),
              -1: (np.minimum(szB_ask, szA_bid) >= cfg.min_top_size_frac * qreq_a * cfg.liquidity_haircut)}
    # ---- episodes ----
    eps = []
    for d in (1, -1):
        det = np.zeros(n, bool)
        det[sl] = res[d]["gross"][sl] >= cfg.detect_min_bps
        starts = np.flatnonzero(det & ~np.r_[False, det[:-1]])
        ends = np.flatnonzero(det & ~np.r_[det[1:], False])
        for s, e in zip(starts, ends):
            eps.append((s, e, d))
    eps.sort()
    if M.rel in (Rel.UNVERIFIED,):
        base_reason = "unverified_mapping"
    else:
        base_reason = ""
    rows, execs = [], []
    busy_until = -1
    pools = _Pools(cfg, M) if cfg.mode == "prefunded" else None
    rebal_cost = {}
    last_day = None
    for s, e, d in eps:
        row = {"ts": idx[s], "dir": d, "gross_bps": float(res[d]["gross"][s]), "duration_s": float((e - s + 1) * step),
               "net_top_bps": float(res[d]["net_top"][s]), "class": "D", "reason": "", "net_pnl": 0.0}
        reason = base_reason
        if not reason and not both_open[s]:
            reason = "no_session_overlap"
        elif not reason and not ok_session[s]:
            reason = "session_filtered"
        elif not reason and not fresh[s]:
            reason = "stale_quote"
        elif not reason and not fx_ok[s]:
            reason = "unreliable_fx"
        elif not reason and not top_ok[d][s]:
            reason = "insufficient_liquidity"
        elif not reason and res[d]["net_top"][s] < cfg.min_net_bps:
            reason = "negative_net_top_of_book"
        elif not reason and s <= busy_until:
            reason = "busy_cooldown"
        if reason:
            row["reason"] = reason
            rows.append(row)
            continue
        day = idx[s].date()
        if pools is not None and day != last_day:
            if last_day is not None:
                c = pools.rebalance(M, s)
                if c:
                    rebal_cost[idx[s].normalize()] = rebal_cost.get(idx[s].normalize(), 0.0) + c
            last_day = day
        ex = _execute(M, cfg, s, d, rng, pools)
        busy_until = ex.pop("done_i") + cfg.cooldown_bars
        row.update({k: ex[k] for k in ("net_pnl",)})
        execs.append({**ex, "ts": idx[s], "dir": d})
        # classification of a simulated execution
        if M.rel == Rel.RELATED:
            row["class"], row["reason"] = ("C", "related_not_identical") if ex["net_pnl"] > 0 else ("D", "negative_net_after_execution")
        elif ex["status"] in ("no_inventory", "rejected", "closed"):
            row["class"], row["reason"] = "D", ex["status"]
        elif ex["net_pnl"] <= 0:
            row["class"], row["reason"] = "D", "negative_net_after_execution"
        elif M.mode != "depth":
            row["class"], row["reason"] = "B", f"data_limited_{M.mode}"
        elif ex["status"] != "both":
            row["class"], row["reason"] = "B", f"incomplete_execution_{ex['status']}"
        else:
            row["class"], row["reason"] = "A", ""
        rows.append(row)
    ep = pd.DataFrame(rows)
    ex = pd.DataFrame(execs)
    daily_extra = pd.Series(rebal_cost, dtype=float)
    # depositary fee accrual on ADR inventory (prefunded)
    dep = 0.0
    if pools is not None and cfg.depositary_fee_annual_per_share > 0:
        yrs = (idx[i1 - 1] - idx[i0]).days / 365
        dep = pools.avg_inventory() * cfg.depositary_fee_annual_per_share * yrs
    return {"episodes": ep, "execs": ex, "rebalance_cost": daily_extra, "depositary_cost": dep, "mode": M.mode,
            "capital": (2 * cfg.pool_usd) if cfg.mode == "prefunded" else cfg.trade_size_usd * (1 + cfg.short_margin),
            "n_bars": i1 - i0, "step": step, "rel": M.rel.name}


class _Pools:
    def __init__(self, cfg, M):
        p0 = float(M.askA[0])
        self.cfg = cfg
        self.init_inv = cfg.pool_usd / 2 / p0
        self.init_cash = cfg.pool_usd / 2
        self.inv = {"A": self.init_inv, "B": self.init_inv}      # A-instrument units
        self.cash = {"A": self.init_cash, "B": self.init_cash}   # A-ccy value
        self.samples = [2 * self.init_inv]

    def rebalance(self, M, i):
        px = float(M.askA[i])
        moved_sh = abs(self.inv["A"] - self.init_inv) + abs(self.inv["B"] - self.init_inv)
        moved_cash = abs(self.cash["A"] - self.init_cash) + abs(self.cash["B"] - self.init_cash)
        c = ((self.cfg.transfer_bps * moved_sh * px + self.cfg.fx_bps * moved_cash) / 1e4 / 2 + self.cfg.conversion_fee_per_share * moved_sh / 2) * self.cfg.cost_mult
        self.inv = {"A": self.init_inv, "B": self.init_inv}
        self.cash = {"A": self.init_cash, "B": self.init_cash}
        return c

    def avg_inventory(self):
        return float(np.mean(self.samples))


def _leg(M, cfg, v, j, qa, limit_px, side, rng):
    """Attempt a fill on venue v ('A'|'B') at bar j. Returns (filled_qa, vwap_A_ccy, status)."""
    if j >= len(M.idx):
        return 0.0, np.nan, "closed"
    if not (M.open_a[j] if v == "A" else M.open_b[j]):
        return 0.0, np.nan, "closed"
    if rng.random() < cfg.p_reject:
        return 0.0, np.nan, "rejected"
    b = M.V[v]
    scale = 1.0 if v == "A" else M.rb               # venue units per A unit
    q_v = qa * scale
    px, sz = (b["ask_px"][j], b["ask_sz"][j]) if side == "buy" else (b["bid_px"][j], b["bid_sz"][j])
    f, vw = market.consume(px, sz * cfg.liquidity_haircut, q_v, limit_px, side)
    if f <= 0:
        return 0.0, np.nan, "no_liquidity"
    fx = 1.0 if v == "A" else M.fx[j]
    # venue price per venue unit -> A ccy per A unit
    return f / scale, vw * fx * scale, "ok"


def _fees(cfg, v, notional_a, side, fx):
    f = cfg.fees_a if v == "A" else cfg.fees_b
    loc = notional_a / fx
    return f.trade_cost(loc, side) * fx * cfg.cost_mult


def _execute(M, cfg, i, d, rng, pools):
    step = M.step
    X, Y = ("A", "B") if d == 1 else ("B", "A")        # buy venue X, sell venue Y
    dX, dY = (cfg.delay_ms_a, cfg.delay_ms_b) if d == 1 else (cfg.delay_ms_b, cfg.delay_ms_a)
    sigX = (M.V[X]["ask_px"][i, 0])
    sigY = (M.V[Y]["bid_px"][i, 0])
    qa = cfg.trade_size_usd / float(M.askA[i])
    status = "both"
    if pools is not None:                                 # inventory / cash limits (separate capital pools)
        px = float(M.askA[i])
        qa_lim = min(pools.inv[Y], pools.cash[X] / px)
        if qa_lim < 0.1 * qa:
            return dict(status="no_inventory", net_pnl=0.0, done_i=i, hedged_usd=0.0, residual_usd=0.0, unhedged_usd_s=0.0,
                        slippage_bps=0.0, delay_s=0.0, fees=0.0, financing=0.0, gross_pnl=0.0, buy_fill=0.0, sell_fill=0.0, req=qa, unwind_pnl=0.0)
        qa = min(qa, qa_lim)
    bx, by = bars(dX, step), bars(dY, step)
    lim_b = sigX * (1 + cfg.limit_slip_bps / 1e4)
    lim_s = sigY * (1 - cfg.limit_slip_bps / 1e4)
    jx, jy = i + bx, i + by
    if cfg.leg_order == "parallel":
        fx_q, vx, sx = _leg(M, cfg, X, jx, qa, lim_b, "buy", rng)
        fy_q, vy, sy = _leg(M, cfg, Y, jy, qa, lim_s, "sell", rng)
    elif cfg.leg_order == "buy_first":
        fx_q, vx, sx = _leg(M, cfg, X, jx, qa, lim_b, "buy", rng)
        jy = max(jy, jx + by) if fx_q > 0 else jy
        fy_q, vy, sy = _leg(M, cfg, Y, jy, fx_q, lim_s, "sell", rng) if fx_q > 0 else (0.0, np.nan, "skipped")
    else:  # sell_first
        fy_q, vy, sy = _leg(M, cfg, Y, jy, qa, lim_s, "sell", rng)
        jx = max(jx, jy + bx) if fy_q > 0 else jx
        fx_q, vx, sx = _leg(M, cfg, X, jx, fy_q, lim_b, "buy", rng) if fy_q > 0 else (0.0, np.nan, "skipped")
    fxj = lambda j: M.fx[min(j, len(M.fx) - 1)]
    buy_cost = fx_q * vx if fx_q > 0 else 0.0
    sell_proc = fy_q * vy if fy_q > 0 else 0.0
    fees = 0.0
    if fx_q > 0:
        fees += _fees(cfg, X, buy_cost, "buy", 1.0 if X == "A" else fxj(jx))
    if fy_q > 0:
        fees += _fees(cfg, Y, sell_proc, "sell", 1.0 if Y == "A" else fxj(jy))
    hedged = min(fx_q, fy_q)
    notional_h = hedged * float(M.askA[i])
    financing = 0.0
    if cfg.mode == "simultaneous" and hedged > 0:
        fyc = cfg.fees_a if Y == "A" else cfg.fees_b
        financing = (fyc.borrow_bps_annual * cfg.transfer_days / 365 + cfg.transfer_bps + cfg.fx_bps) * notional_h / 1e4 \
                    + cfg.conversion_fee_per_share * hedged
        financing *= cfg.cost_mult
    # residual unwind
    resid = fx_q - fy_q
    unwind_pnl, unhedged_s, resid_usd = 0.0, 0.0, abs(resid) * float(M.askA[i])
    done = max(jx, jy)
    if abs(resid) > 1e-9:
        v, side = (X, "sell") if resid > 0 else (Y, "buy")
        t0 = done + bars(cfg.unwind_delay_s * 1000, step)
        j = t0
        n = len(M.idx)
        while j < n and j < t0 + 360 and not (M.open_a[j] if v == "A" else M.open_b[j]):
            j += 1
        got, vw = (0.0, np.nan)
        if j < n and (M.open_a[j] if v == "A" else M.open_b[j]):
            got, vw, _ = _leg(M, cfg, v, j, abs(resid), None, side, np.random.default_rng(0))
        else:
            j = n - 1
        rest = abs(resid) - got
        cash = 0.0
        if got > 0:
            cash += got * vw * (1 if side == "sell" else -1)
            fees += _fees(cfg, v, got * vw, side, 1.0 if v == "A" else fxj(j))
        if rest > 1e-9:                                     # stuck: mark at mid with penalty
            midv = float((M.V[v]["ask_px"][min(j, n - 1), 0] + M.V[v]["bid_px"][min(j, n - 1), 0]) / 2) * (1.0 if v == "A" else fxj(j) * M.rb)
            pen = cfg.stuck_penalty_bps / 1e4
            cash += rest * midv * ((1 - pen) if side == "sell" else -(1 + pen))
        unwind_pnl = cash
        done = max(done, j)
        unhedged_s = resid_usd * (j - min(jx, jy)) * step
    gross = sell_proc - buy_cost + unwind_pnl
    net = gross - fees - financing
    if pools is not None:
        px = float(M.askA[i])
        pools.cash[X] -= buy_cost + (0 if resid <= 0 else 0)
        pools.inv[X] += fx_q - (resid if resid > 0 else 0)
        pools.inv[Y] -= fy_q + (-resid if resid < 0 else 0)
        pools.cash[Y] += sell_proc
        pools.samples.append(pools.inv["A"] + pools.inv["B"])
    if fx_q <= 0 and fy_q <= 0:
        status = sx if sx != "ok" else sy
    elif fx_q <= 0 or fy_q <= 0:
        status = "one_leg"
    elif abs(resid) > 1e-9 or min(fx_q, fy_q) < 0.999 * qa:
        status = "partial"
    sig_buy, sig_sell = float(M.askA[i] if d == 1 else M.askBe[i]), float(M.bidBe[i] if d == 1 else M.bidA[i])
    slip = 0.0
    if hedged > 0:
        slip = ((vx - sig_buy) / sig_buy + (sig_sell - vy) / sig_sell) * 1e4
    return dict(status=status, net_pnl=net, gross_pnl=gross, fees=fees, financing=financing, unwind_pnl=unwind_pnl,
                hedged_usd=notional_h, residual_usd=resid_usd, unhedged_usd_s=unhedged_s, slippage_bps=slip,
                delay_s=(max(jx, jy) - i) * step, buy_fill=fx_q / qa if qa else 0.0, sell_fill=fy_q / qa if qa else 0.0,
                req=qa, done_i=done)
