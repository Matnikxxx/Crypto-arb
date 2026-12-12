"""Live public market data across exchanges, for monitoring and paper trading.
WebSocket (native adapters in cryptoconn.ws) where available, REST polling otherwise or as fallback when a WS feed is
restricted/failed. Every book passes `quality.book_problems` before anyone may use it: a stale, crossed, empty or
unsorted book is never returned as executable data. Runtime is always bounded by the caller."""
from __future__ import annotations

import asyncio
import time

from cryptoconn.registry import NATIVE_WS
from cryptoconn.rest import get_client

from . import quality


class LiveMarketData:
    def __init__(self, symbols_by_exchange: dict, *, xcfg: dict | None = None, poll_s=10.0, depth=20, max_age_ms=5000,
                 use_ws=True, client_factory=None, store=None, record_every_s=None, clock=time.time):
        self.symbols = {ex: list(s) for ex, s in symbols_by_exchange.items() if s}
        self.xcfg = xcfg or {"exchanges": {}, "defaults": {}}
        self.poll_s, self.depth, self.max_age_ms, self.use_ws = poll_s, depth, max_age_ms, use_ws
        self.client_factory = client_factory or (lambda ex: get_client(ex))
        self.store, self.record_every_s, self.clock = store, record_every_s, clock
        self.rest_books: dict[tuple, object] = {}
        self.feeds: dict[str, object] = {}
        self.stats: dict[str, dict] = {ex: {"source": None, "rest_ok": 0, "rest_errors": 0, "last_error": None, "last_update_ms": None,
                                            "latency_ms": None} for ex in self.symbols}
        self._stop = False
        self._last_record = 0.0

    # ---- consumer API ---------------------------------------------------------------------
    def book(self, exchange, symbol, max_age_ms=None):
        """Freshest valid book from WS or REST, else None (with the reason recorded in rejected counts)."""
        lim = max_age_ms or self.max_age_ms
        cands = []
        f = self.feeds.get(exchange)
        if f is not None and f.status == "connected":
            ob = f.snapshot(symbol, self.depth, lim / 1000)
            if ob is not None:
                cands.append(ob)
        ob = self.rest_books.get((exchange, symbol))
        if ob is not None:
            cands.append(ob)
        best = None
        for ob in sorted(cands, key=lambda o: -o.local_ts_ms):
            probs = quality.book_problems(ob, lim)
            if not probs:
                best = ob
                break
            s = self.stats[exchange].setdefault("rejected", {})
            for p in probs:
                s[p] = s.get(p, 0) + 1
        return best

    def books(self, max_age_ms=None) -> dict:
        """{(exchange, symbol): OrderBook} of every currently valid book."""
        out = {}
        for ex, syms in self.symbols.items():
            for s in syms:
                ob = self.book(ex, s, max_age_ms)
                if ob is not None:
                    out[(ex, s)] = ob
        return out

    def health(self) -> dict:
        out = {}
        for ex in self.symbols:
            h = dict(self.stats[ex])
            f = self.feeds.get(ex)
            if f is not None:
                fh = f.health()
                h["ws"] = {k: fh.get(k) for k in ("status", "messages", "book_updates", "reconnects", "resyncs", "latency_median_ms", "errors")}
            h["valid_books"] = sum(1 for s in self.symbols[ex] if self.book(ex, s) is not None)
            out[ex] = h
        return out

    def stop(self):
        self._stop = True
        for f in self.feeds.values():
            f.stop()

    # ---- runners ----------------------------------------------------------------------------
    async def _poll(self, ex, client):
        while not self._stop:
            t0 = self.clock()
            ws = self.feeds.get(ex)
            ws_ok = ws is not None and ws.status == "connected"
            for s in self.symbols[ex]:
                if self._stop:
                    return
                if ws_ok and ws.snapshot(s, self.depth) is not None:
                    continue                                   # WS is serving this symbol: no REST call needed
                try:
                    q0 = time.perf_counter()
                    ob = await asyncio.to_thread(client.order_book, s, self.depth)
                    self.stats[ex]["latency_ms"] = round((time.perf_counter() - q0) * 1000)
                    self.rest_books[(ex, s)] = ob
                    self.stats[ex]["rest_ok"] += 1
                    self.stats[ex]["last_update_ms"] = ob.local_ts_ms
                    self.stats[ex]["source"] = self.stats[ex]["source"] or "rest"
                except Exception as e:                      # classified by RestClient; record, keep going
                    self.stats[ex]["rest_errors"] += 1
                    self.stats[ex]["last_error"] = f"{type(e).__name__}: {str(e)[:160]}"
                    if getattr(e, "category", None) == "restricted":
                        self.stats[ex]["source"] = "restricted"
                        return                              # geo-blocked: stop hammering
            # never poll aggressively: at least poll_s between rounds, and at least the exchange's own rate limit per call
            min_gap = max(self.poll_s, len(self.symbols[ex]) * getattr(getattr(client, "ex", None), "rateLimit", 0) / 1000)
            await asyncio.sleep(max(0.0, min_gap - (self.clock() - t0)))

    async def _ws(self, ex, client):
        from cryptoconn.connectivity import build_protocol
        from cryptoconn.ws.runner import WsFeed
        s = {**self.xcfg.get("defaults", {}), **self.xcfg.get("exchanges", {}).get(ex, {})}
        markets = {sym: client.ex.markets[sym] for sym in self.symbols[ex] if sym in client.ex.markets}
        if not markets:
            return
        feed = WsFeed(ex, build_protocol(ex, s, client, markets), list(markets), depth=self.depth, stale_after=s.get("ws_stale_s", 20.0))
        self.feeds[ex] = feed
        self.stats[ex]["source"] = "ws"
        await feed.run(None)
        if feed.status in ("restricted", "failed"):
            self.stats[ex]["source"] = "rest_fallback"

    async def _record(self):
        while not self._stop and self.store is not None and self.record_every_s:
            for ob in self.books().values():
                self.store.insert_snapshot(ob, self.depth)
            self.store.commit()
            await asyncio.sleep(self.record_every_s)

    async def run(self, duration_s: float, on_tick=None, tick_s=5.0):
        """Run collectors for duration_s seconds (hard bound), calling `await on_tick(self)` every tick_s."""
        tasks = []
        for ex in self.symbols:
            try:
                client = self.client_factory(ex)
                await asyncio.to_thread(client.load_markets)
            except Exception as e:
                self.stats[ex].update(source="failed", last_error=f"{type(e).__name__}: {str(e)[:160]}")
                continue
            if self.use_ws and ex in NATIVE_WS:
                tasks.append(asyncio.create_task(self._ws(ex, client)))
            tasks.append(asyncio.create_task(self._poll(ex, client)))
        if self.record_every_s and self.store is not None:
            tasks.append(asyncio.create_task(self._record()))
        end = self.clock() + duration_s
        try:
            while not self._stop and self.clock() < end:
                await asyncio.sleep(min(tick_s, max(0.0, end - self.clock())))
                if on_tick is not None and not self._stop:
                    await on_tick(self)
        finally:
            self.stop()
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            if self.store is not None:
                self.store.commit()
