"""Executable cross-exchange opportunity evaluation for ONE equivalent spot instrument on two exchanges.
Gross spread is never profit: net = sell proceeds (book walk) - buy cost (book walk) - taker fees on both legs
- slippage buffer - latency price-risk allowance [- transfer costs/risk in transfer mode].
Classes (adapted from strategies/CROSS_EXCHANGE_ARBITRAGE_STRATEGY.md §10):
  A  executable in simulation: fresh valid books, both legs fully fillable at the chosen size from displayed depth,
     exchange minimums met, pre-funded inventory sufficient, net edge >= threshold.
  B  potential: positive net but something is unverified (transfer path/withdrawals unverified).
Size is capped by the pre-funded inventory actually available (flag `inventory_capped`); if that inventory cannot
cover the exchange minimum order the opportunity is D (`below_min_order_*`).
  D  invalid: stale/crossed/empty book, no gross spread, negative/below-threshold net, illiquid, below minimums."""
from __future__ import annotations

import dataclasses as dc
import math

from marketdata.quality import book_problems

from .fill import round_down, walk


QUOTE_BUFFER = 1.002       # same safety margin the risk engine applies to available quote balances


@dc.dataclass
class Venue:
    exchange: str
    symbol: str
    book: object                    # cryptoconn.models.OrderBook
    taker_bps: float
    fee_source: str = "default"
    amount_step: float | None = None
    precision_mode: int | None = None
    min_amount: float | None = None
    min_cost: float | None = None
    latency_ms: float = 500.0


@dc.dataclass
class Params:
    max_notional: float = 50.0
    min_net_edge_bps: float = 5.0
    slippage_buffer_bps: float = 2.0
    latency_vol_bps_per_sqrt_s: float = 2.0
    max_age_ms: int = 5000
    mode: str = "prefunded"                 # prefunded | transfer
    transfer_delay_min: float = 30.0
    transfer_fee_quote: float = 5.0
    transfer_risk_z: float = 2.0
    transfer_vol_bps_per_sqrt_min: float = 15.0
    withdrawals_verified: bool = False


def _candidate_qtys(asks, bids, qmax):
    cuts = set()
    for side in (asks, bids):
        c = 0.0
        for _, s in side:
            c += s
            if c >= qmax:
                break
            cuts.add(c)
    cuts.add(qmax)
    return sorted(q for q in cuts if q > 0)


def evaluate(buy: Venue, sell: Venue, p: Params, quote_avail=math.inf, base_avail=math.inf, now=None) -> dict:
    """Buy on `buy` (consume its asks), sell on `sell` (consume its bids). quote_avail: quote balance on the buy
    exchange; base_avail: base balance on the sell exchange (pre-funded model: no instant transfers)."""
    r = {"symbol": buy.symbol, "buy_exchange": buy.exchange, "sell_exchange": sell.exchange, "class": "D", "reason": "",
         "buy_fee_bps": buy.taker_bps, "sell_fee_bps": sell.taker_bps, "fee_sources": [buy.fee_source, sell.fee_source],
         "mode": p.mode, "qty": 0.0, "net_profit": 0.0, "net_bps": None}
    probs = [f"buy_book_{x}" for x in book_problems(buy.book, p.max_age_ms, now)] + \
            [f"sell_book_{x}" for x in book_problems(sell.book, p.max_age_ms, now)]
    if probs:
        r["reason"] = ",".join(probs)
        return r
    ask, bid = buy.book.asks[0][0], sell.book.bids[0][0]
    r.update(buy_price=ask, sell_price=bid, gross_spread_bps=(bid / ask - 1) * 1e4,
             book_age_ms=max(buy.book.age_ms(now), sell.book.age_ms(now)))
    if bid <= ask:
        r["reason"] = "no_gross_spread"
        return r
    qmax = min(p.max_notional / ask, quote_avail / (ask * (1 + buy.taker_bps / 1e4) * QUOTE_BUFFER), base_avail)
    inv_limited = qmax < p.max_notional / ask * (1 - 1e-9)
    if qmax <= 0:
        r["reason"] = "no_inventory"
        return r
    lat_s = max(buy.latency_ms, sell.latency_ms) / 1000
    risk_bps = p.latency_vol_bps_per_sqrt_s * math.sqrt(lat_s)
    best, budget_hit = None, False
    for q in _candidate_qtys(buy.book.asks, sell.book.bids, qmax):
        q = round_down(round_down(q, buy.amount_step, buy.precision_mode), sell.amount_step, sell.precision_mode)
        if q <= 0:
            continue
        fb, fs = walk(buy.book.asks, "buy", qty=q), walk(sell.book.bids, "sell", qty=q)
        if not (fb.complete and fs.complete):
            continue
        if fb.notional * (1 + buy.taker_bps / 1e4) * QUOTE_BUFFER > quote_avail * (1 + 1e-9):
            budget_hit = True
            continue                                   # walking the book costs more than the quote we hold there
        fees = fb.notional * buy.taker_bps / 1e4 + fs.notional * sell.taker_bps / 1e4
        buffer = (fb.notional + fs.notional) * p.slippage_buffer_bps / 1e4
        lat_risk = fb.notional * risk_bps / 1e4
        transfer = 0.0
        if p.mode == "transfer":
            transfer = p.transfer_fee_quote + fb.notional * p.transfer_risk_z * p.transfer_vol_bps_per_sqrt_min * math.sqrt(p.transfer_delay_min) / 1e4
        gross = fs.notional - fb.notional
        net = gross - fees - buffer - lat_risk - transfer
        if best is None or net > best["net_profit"]:
            best = {"qty": q, "buy_vwap": fb.avg, "sell_vwap": fs.avg, "buy_notional": fb.notional, "sell_notional": fs.notional,
                    "gross_profit": gross, "fees": fees, "slippage_cost": (fb.notional - q * ask) + (q * bid - fs.notional),
                    "slippage_buffer": buffer, "latency_risk": lat_risk, "transfer_cost": transfer, "net_profit": net,
                    "levels": [fb.levels, fs.levels]}
    if best is None:
        r["reason"] = "inventory_exhausted" if budget_hit or inv_limited else "insufficient_depth_or_precision"
        return r
    r.update(best)
    r["inventory_capped"] = inv_limited
    r["required_capital"] = best["buy_notional"] * (1 + buy.taker_bps / 1e4) + best["qty"] * ask   # quote on A + base on B
    r["net_bps"] = best["net_profit"] / best["buy_notional"] * 1e4
    r["net_roi"] = best["net_profit"] / r["required_capital"]
    r["liquidity_quote"] = min(sum(px * s for px, s in buy.book.asks), sum(px * s for px, s in sell.book.bids))
    for v, n in ((buy, best["buy_notional"]), (sell, best["sell_notional"])):
        if (v.min_amount and best["qty"] < v.min_amount) or (v.min_cost and n < v.min_cost):
            r["reason"] = f"below_min_order_{v.exchange}"
            return r
    if r["net_profit"] <= 0:
        r["reason"] = "negative_net_after_costs"
        return r
    if r["net_bps"] < p.min_net_edge_bps:
        r["reason"] = "below_min_net_edge"
        return r
    if p.mode == "transfer" and not p.withdrawals_verified:
        r["class"], r["reason"] = "B", "transfer_path_unverified"
    else:
        r["class"] = "A"
    return r


def scan(group_books: dict, meta: dict, p: Params, inventory=None, now=None) -> list[dict]:
    """group_books: {exchange: OrderBook} for ONE equivalent instrument. meta: {exchange: dict(Venue kwargs minus book)}.
    inventory(exchange) -> (quote_avail, base_avail) or None for unlimited. Evaluates every ordered exchange pair."""
    out = []
    exs = sorted(group_books)
    for b in exs:
        for s in exs:
            if b == s:
                continue
            vb = Venue(book=group_books[b], **meta[b])
            vs = Venue(book=group_books[s], **meta[s])
            qa = inventory(b)[0] if inventory else math.inf
            ba = inventory(s)[1] if inventory else math.inf
            out.append(evaluate(vb, vs, p, qa, ba, now))
    return out
