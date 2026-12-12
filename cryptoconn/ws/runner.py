"""Generic WS runner: connect, subscribe, app-level ping, stale detection, reconnect with exponential backoff,
handshake-restriction detection, health stats. Bounded by `duration` (never runs forever by default)."""
from __future__ import annotations

import asyncio
import json
import random
import statistics
import time

from ..models import now_ms
from .book import Book
from .protocols import ProtocolError, ResyncNeeded


class WsFeed:
    def __init__(self, exchange, protocol, symbols, *, depth=50, stale_after=20.0, backoff=(1.0, 30.0), connect=None,
                 clock=time.time, sleep=asyncio.sleep, on_book=None, on_bba=None, max_failures=8):
        self.exchange, self.proto, self.symbols, self.depth = exchange, protocol, list(symbols), depth
        self.stale_after, self.backoff, self.clock, self.sleep = stale_after, backoff, clock, sleep
        self.on_book, self.on_bba, self.max_failures = on_book, on_bba, max_failures
        if connect is None:
            import websockets
            connect = websockets.connect
        self.connect = connect
        self.books: dict[str, Book] = {}
        self.local_ts: dict[str, int] = {}
        self.ex_ts: dict[str, int | None] = {}
        self.nonce: dict[str, int | None] = {}
        self.bba: dict[str, dict] = {}
        self.counters: dict[str, int] = {}
        self.latencies: list[int] = []
        self.errors: list[str] = []
        self.status = "idle"            # idle | connected | reconnecting | restricted | failed | done
        self.first_book_s: float | None = None
        self._t0 = None
        self._stop = False

    # ---- API used by protocols --------------------------------------------------------
    def count(self, k, n=1):
        self.counters[k] = self.counters.get(k, 0) + n

    def book(self, sym) -> Book:
        return self.books.setdefault(sym, Book())

    def set_bba(self, sym, bid, bsz, ask, asz, ts):
        self.bba[sym] = {"bid": bid, "bid_size": bsz, "ask": ask, "ask_size": asz, "exchange_ts_ms": ts, "local_ts_ms": now_ms()}
        self.count("bba_updates")
        if self.on_bba:
            self.on_bba(self.exchange, sym, self.bba[sym])

    def updated(self, sym, ex_ts, nonce):
        b = self.books[sym]
        now = now_ms()
        self.local_ts[sym], self.ex_ts[sym], self.nonce[sym] = now, ex_ts, nonce
        self.count("book_updates")
        if ex_ts:
            self.latencies = (self.latencies + [now - int(ex_ts)])[-500:]
        if self.first_book_s is None and b.bids and b.asks:
            self.first_book_s = self.clock() - self._t0
        if b.crossed:
            self.count("crossed_books")
        hi, lo = b.best()
        if hi is not None and lo is not None:
            bid, ask = b.bids[hi], b.asks[lo]
            self.bba[sym] = {"bid": hi, "bid_size": float(bid[1]), "ask": lo, "ask_size": float(ask[1]), "exchange_ts_ms": ex_ts, "local_ts_ms": now}
            if self.on_bba:
                self.on_bba(self.exchange, sym, self.bba[sym])
        if self.on_book:
            self.on_book(self.exchange, sym, b)

    # ---- consumer API ------------------------------------------------------------------
    def snapshot(self, sym, depth=None, max_age_s=None):
        """Latest ws OrderBook, or None if absent / stale / crossed (never serve suspect data)."""
        b = self.books.get(sym)
        if not b or sym not in self.local_ts:
            return None
        ob = b.to_orderbook(self.exchange, sym, depth or self.depth, self.ex_ts.get(sym), self.local_ts[sym], self.nonce.get(sym))
        if ob.crossed or ob.is_stale(int((max_age_s or self.stale_after) * 1000)):
            return None
        return ob

    def health(self) -> dict:
        lat = self.latencies
        return {"exchange": self.exchange, "status": self.status, **self.counters, "first_book_s": self.first_book_s,
                "latency_median_ms": statistics.median(lat) if lat else None,
                "latency_p95_ms": sorted(lat)[int(len(lat) * 0.95) - 1] if len(lat) >= 20 else None,
                "symbols_with_book": sorted(s for s in self.books if self.snapshot(s) is not None), "errors": self.errors[-5:]}

    def stop(self):
        self._stop = True

    # ---- main loop ---------------------------------------------------------------------
    async def run(self, duration: float | None = None):
        self._t0 = self.clock()
        end = self._t0 + duration if duration else None
        fails = 0
        while not self._stop and (end is None or self.clock() < end):
            try:
                await self._session(end)
                fails = 0
            except ResyncNeeded as e:
                self.count("resyncs")
                self.errors.append(f"resync: {e}")
            except ProtocolError as e:
                self.errors.append(f"protocol: {e}")
                self.status = "failed"
                if e.category != "network":
                    break
                fails += 1
            except Exception as e:                           # connection errors: classify, back off
                status = getattr(getattr(e, "response", None), "status_code", None)
                self.errors.append(f"{type(e).__name__}: {str(e)[:150]}")
                if status in (403, 451) or any(h in str(e).lower() for h in ("451", "restricted", "forbidden")):
                    self.status = "restricted"                # geo/WAF block: retrying would only hammer the host
                    break
                fails += 1
                self.count("connect_errors")
                if fails >= self.max_failures:
                    self.status = "failed"
                    break
            if end is not None and self.clock() >= end:
                break
            self.status = "reconnecting"
            self.books.clear(); self.local_ts.clear(); self.bba.clear()      # never serve pre-disconnect data
            delay = min(self.backoff[1], self.backoff[0] * 2 ** max(fails - 1, 0)) * (1 + random.random() * 0.2)   # 20% jitter
            if end is not None:
                delay = min(delay, max(end - self.clock(), 0))
            self.count("reconnects")
            await self.sleep(delay)
        if self.status not in ("restricted", "failed"):
            self.status = "done"

    async def _session(self, end):
        url = self.proto.url(self.symbols)
        async with self.connect(url, open_timeout=15, ping_interval=20, ping_timeout=20, max_size=2 ** 25) as ws:
            self.proto.reset()
            self.count("connects")
            self.status = "connected"
            for m in self.proto.subscribe_messages(self.symbols):
                await ws.send(m if isinstance(m, str) else json.dumps(m))
            last_msg = last_ping = self.clock()
            while not self._stop:
                now = self.clock()
                if end is not None and now >= end:
                    return
                wait = min(self.stale_after, (self.proto.ping_interval or self.stale_after), (end - now) if end else 1e9)
                try:
                    raw = await asyncio.wait_for(ws.recv(), max(wait, 0.01))
                except asyncio.TimeoutError:
                    now = self.clock()
                    if end is not None and now >= end:
                        return
                    if now - last_msg >= self.stale_after:
                        self.count("stale_events")
                        self.errors.append(f"stale: no data for {now - last_msg:.0f}s")
                        return                                 # reconnect
                else:
                    last_msg = self.clock()
                    self.count("messages")
                    await self.proto.handle(raw if isinstance(raw, str) else raw.decode(), self)
                if self.proto.ping_payload is not None and self.clock() - last_ping >= (self.proto.ping_interval or 1e9):
                    p = self.proto.ping_payload                 # app-level keepalive (OKX/Bybit/Kraken), independent of traffic
                    await ws.send(p if isinstance(p, str) else json.dumps(p))
                    last_ping = self.clock()
