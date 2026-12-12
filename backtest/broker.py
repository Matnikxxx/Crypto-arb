"""Simulated execution. Only data at or after the order's execution time is used; never data from before submission
that the order could not have traded on, and never data from the future relative to the engine clock.

candle model (approximate, labelled so in reports): a market order submitted at bar close fills at the OPEN of the
first bar starting at/after submit_ts (+latency when latency >= 1 bar), price worsened by slippage_bps, quantity capped
at max_participation x that bar's volume (rest unfilled). Candles cannot show intrabar liquidity or spread.

book model: an order fills against the first order-book snapshot for its exchange/symbol with local ts >= submit_ts +
latency, by walking displayed depth (partial if depth runs out). No snapshot within max_wait_ms -> order fails."""
from __future__ import annotations

from xarb.fill import walk

from .portfolio import FillRec, Order


class SimBroker:
    def __init__(self, fees_bps: dict, *, slippage_bps=5.0, latency_ms=500, max_participation=0.1, max_wait_ms=5000,
                 tf_ms=None, latency_by_exchange=None, fee_multiplier=1.0):
        self.fees_bps, self.slip, self.latency = fees_bps, slippage_bps, latency_ms
        self.lat_ex = latency_by_exchange or {}
        self.part, self.max_wait, self.tf_ms, self.fee_mult = max_participation, max_wait_ms, tf_ms, fee_multiplier
        self.bars: dict[tuple, tuple] = {}      # (ex, sym) -> (ts, o, h, l, c, v) latest bar seen
        self.books: dict[tuple, object] = {}    # (ex, sym) -> OrderBook latest seen
        self.failed: list[dict] = []

    def fee(self, exchange, notional):
        bps = self.fees_bps.get(exchange, self.fees_bps.get("default", 10.0))
        return notional * bps * self.fee_mult / 1e4

    def lat(self, exchange):
        return self.lat_ex.get(exchange, self.latency)

    def on_bar(self, ex, sym, bar):
        self.bars[(ex, sym)] = bar

    def on_book(self, ob):
        self.books[(ob.exchange, ob.symbol)] = ob

    def try_fill(self, o: Order, now: int):
        """Returns FillRec, None (not yet executable: wait) or 'failed'."""
        k = (o.exchange, o.symbol)
        ob = self.books.get(k)
        if ob is not None:
            if ob.local_ts_ms < o.submit_ts + self.lat(o.exchange):
                return "failed" if now - o.submit_ts > self.lat(o.exchange) + self.max_wait else None
            levels = ob.asks if o.side == "buy" else ob.bids
            f = walk(levels, o.side, qty=o.qty, limit=o.limit if o.type == "limit" else None)
            if f.filled <= 0:
                self.failed.append({"order": o.id, "ts": now, "reason": "no_liquidity_at_limit" if o.type == "limit" else "empty_book"})
                return "failed"
            ref = o.ref_price or f.best
            slip = (f.notional - f.filled * ref) if o.side == "buy" else (f.filled * ref - f.notional)
            return FillRec(o.id, o.trade_id, ob.local_ts_ms, o.exchange, o.symbol, o.side, f.filled, f.avg,
                           self.fee(o.exchange, f.notional), slip, o.qty, "book")
        bar = self.bars.get(k)
        if bar is None:
            return None
        ts, op, hi, lo, cl, vol = bar
        lat = self.lat(o.exchange)
        earliest = o.submit_ts + (lat if self.tf_ms and lat >= self.tf_ms else 0)
        if ts < earliest:
            return None
        if o.type == "limit" and o.limit is not None and ((o.side == "buy" and lo > o.limit) or (o.side == "sell" and hi < o.limit)):
            self.failed.append({"order": o.id, "ts": now, "reason": "limit_not_reached"})
            return "failed"
        px = op * (1 + self.slip / 1e4) if o.side == "buy" else op * (1 - self.slip / 1e4)
        if o.type == "limit" and o.limit is not None:
            px = min(px, o.limit) if o.side == "buy" else max(px, o.limit)
        qty = min(o.qty, self.part * vol) if vol > 0 else 0.0
        if qty <= 0:
            self.failed.append({"order": o.id, "ts": now, "reason": "zero_volume_bar"})
            return "failed"
        slip = abs(px - op) * qty
        return FillRec(o.id, o.trade_id, ts, o.exchange, o.symbol, o.side, qty, px, self.fee(o.exchange, qty * px), slip, o.qty, "candle")
