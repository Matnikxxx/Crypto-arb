"""Event-driven engine shared by backtests and paper trading.
Events are processed strictly in timestamp order, in batches of equal timestamp:
  1 market data of the batch reaches the broker, 2 pending orders execute (only against data at/after their
  execution time), 3 positions are marked, 4 risk state updates (drawdown/daily-loss halts),
  5 the strategy sees ONLY data delivered so far and returns order intents, 6 the risk engine accepts/rejects them.
A bar with open time t is complete at t+tf, so orders from it are submitted at t+tf and can only fill on a later bar.
The strategy object never receives the data source, so it cannot read ahead."""
from __future__ import annotations

import itertools
from typing import Iterable

from .portfolio import Order


class Context:
    """What a strategy may see at decision time."""

    def __init__(self, engine):
        self._e = engine

    @property
    def now(self):
        return self._e.now

    @property
    def portfolio(self):
        return self._e.portfolio

    def book(self, exchange, symbol):
        return self._e.broker.books.get((exchange, symbol))

    def bar(self, exchange, symbol):
        return self._e.broker.bars.get((exchange, symbol))

    def pending(self, trade_id=None):
        return [o for o in self._e.pending if trade_id is None or o.trade_id == trade_id]

    def order(self, **kw) -> Order:
        return Order(id=next(self._e._ids), strategy=self._e.strategy.name, submit_ts=self.now, **kw)


class Engine:
    def __init__(self, strategy, broker, portfolio, risk=None, *, bar_ms=None, record_every_ms=0):
        self.strategy, self.broker, self.portfolio, self.risk = strategy, broker, portfolio, risk
        self.bar_ms = bar_ms                      # set for candle data: decision time = bar open + bar_ms
        self.record_every_ms = record_every_ms
        self.pending: list[Order] = []
        self.rejected: list[dict] = []
        self.partials: list[dict] = []
        self.curve: list[tuple] = []              # (ts, equity, gross_exposure, net_exposure)
        self.now = None
        self._ids = itertools.count(1)
        self._last_ts = None
        self._last_rec = None
        self.ctx = Context(self)
        self.events = 0

    # ---- one batch ------------------------------------------------------------------------
    def step(self, ts: int, bars=(), books=()):
        self.now = ts + (self.bar_ms or 0) if bars else ts
        for ex, sym, bar in bars:
            self.broker.on_bar(ex, sym, bar)
        for ob in books:
            self.broker.on_book(ob)
        self.events += len(bars) + len(books)
        if self._last_ts is not None:
            self.portfolio.accrue_financing(self.now - self._last_ts)
        self._last_ts = self.now
        self._execute()
        for ex, sym, bar in bars:
            self.portfolio.mark(ex, sym, bar[4])
        for ob in books:
            if ob.bids and ob.asks:
                self.portfolio.mark(ob.exchange, ob.symbol, (ob.bids[0][0] + ob.asks[0][0]) / 2)
        if self.risk is not None:
            self.risk.update(self.portfolio, self.now)
        groups: dict[str, list] = {}
        for o in self.strategy.on_step(self.ctx) or []:
            groups.setdefault(o.trade_id, []).append(o)
        for g in groups.values():
            self.submit(g)
        self._record()

    def submit(self, orders):
        """Submit the legs of one decision. Opening legs are risk-checked together; all-or-nothing."""
        orders = [o for o in (orders if isinstance(orders, list) else [orders]) if o.qty > 0]
        if not orders:
            return
        opening = [o for o in orders if o.opening]
        if opening and self.risk is not None:
            ok, reason = self.risk.check_group(opening, self.portfolio, self.now, open_trades=len(self.portfolio.trades))
            if not ok:
                for o in orders:
                    self.rejected.append({"ts": self.now, "strategy": o.strategy, "trade_id": o.trade_id, "exchange": o.exchange,
                                          "symbol": o.symbol, "side": o.side, "qty": o.qty, "reason": reason})
                if hasattr(self.strategy, "on_reject"):
                    self.strategy.on_reject(orders[0], reason)
                return
        self.pending.extend(orders)

    def _execute(self):
        keep = []
        for o in self.pending:
            r = self.broker.try_fill(o, self.now)
            if r is None:
                keep.append(o)
            elif r == "failed":
                self.partials.append({"ts": self.now, "order": o.id, "trade_id": o.trade_id, "requested": o.qty, "filled": 0.0, "status": "failed"})
                if hasattr(self.strategy, "on_fill"):
                    self.strategy.on_fill(o, None)
            else:
                self.portfolio.apply(r)
                if r.qty < o.qty * (1 - 1e-9):
                    self.partials.append({"ts": self.now, "order": o.id, "trade_id": o.trade_id, "requested": o.qty, "filled": r.qty, "status": "partial"})
                if hasattr(self.strategy, "on_fill"):
                    self.strategy.on_fill(o, r)
        self.pending = keep

    def _record(self):
        if self._last_rec is not None and self.now - self._last_rec < self.record_every_ms:
            return
        e = self.portfolio.exposure()
        self.curve.append((self.now, self.portfolio.equity(), e["gross"], e["net"]))
        self._last_rec = self.now

    # ---- drive from a chronological iterator -------------------------------------------------
    def run(self, events: Iterable[tuple]):
        """events: chronological (ts, kind, payload); kind 'bar' payload (ex, sym, (ts,o,h,l,c,v)), kind 'book' payload OrderBook.
        Raises if the iterator goes backwards in time (protects against leaked future data)."""
        cur, bars, books = None, [], []
        for ts, kind, payload in events:
            if cur is not None and ts < cur:
                raise ValueError(f"events out of order: {ts} after {cur}")
            if cur is not None and ts != cur:
                self.step(cur, bars, books)
                bars, books = [], []
            cur = ts
            (bars if kind == "bar" else books).append(payload)
        if cur is not None:
            self.step(cur, bars, books)
        return self
