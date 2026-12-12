"""CCXT-based public REST client: one reused exchange instance (pooled requests.Session) per exchange,
built-in ccxt rate limiter + our retry/backoff, error classification, TTL-cached markets, normalisation."""
from __future__ import annotations

import json
import logging
import os
import random
import time

import ccxt

from . import errors as E
from .models import Candle, Market, OrderBook, Ticker, Trade, now_ms

log = logging.getLogger("cryptoconn.rest")


def _f(x):
    return None if x is None else float(x)


class RestClient:
    def __init__(self, ex_id: str, *, options=None, timeout_ms=15000, retries=3, backoff=1.0, rate_limit_ms=None,
                 sleep=time.sleep, exchange=None, cache_dir=None, markets_ttl=3600):
        self.id, self.retries, self.backoff, self.sleep = ex_id, retries, backoff, sleep
        if exchange is None:
            cls = getattr(ccxt, ex_id)
            exchange = cls({"enableRateLimit": True, "timeout": timeout_ms, **(options or {})})
            if rate_limit_ms:
                exchange.rateLimit = rate_limit_ms
            sess = getattr(exchange, "session", None)
            if sess is not None:                           # connection pooling / keep-alive reuse
                from requests.adapters import HTTPAdapter
                for p in ("https://", "http://"):
                    sess.mount(p, HTTPAdapter(pool_connections=4, pool_maxsize=10))
        self.ex = exchange
        self.cache_dir, self.ttl = cache_dir, markets_ttl
        self._markets_at = 0.0
        self.latency_ms: dict[str, float] = {}
        self.calls = 0
        self.retries_used = 0

    # ---- capability / transport ----------------------------------------------------------
    def supports(self, cap: str) -> bool:
        return bool(self.ex.has.get(cap))

    def _call(self, cap: str, fn, *a, **kw):
        if cap and not self.supports(cap):
            raise E.ConnError("unsupported", f"{self.id} does not support {cap} via ccxt")
        last = None
        for attempt in range(self.retries + 1):
            t0 = time.perf_counter()
            try:
                self.calls += 1
                r = fn(*a, **kw)
                self.latency_ms[cap or fn.__name__] = (time.perf_counter() - t0) * 1000
                return r
            except Exception as ex:                       # classified below; never swallowed silently
                cat = E.classify(ex)
                last = E.ConnError(cat, f"{type(ex).__name__} on {cap or fn.__name__}: {str(ex)[:200]}", ex)
                if cat not in E.RETRYABLE or attempt == self.retries:
                    raise last from ex
                self.retries_used += 1
                wait = self.backoff * 2 ** attempt * (3 if cat == "rate_limit" else 1) + random.random() * 0.25
                log.warning("%s %s: %s; retry in %.1fs", self.id, cap, cat, wait)
                self.sleep(wait)
        raise last

    # ---- markets -------------------------------------------------------------------------
    def load_markets(self, force=False) -> int:
        if not force and self.ex.markets and time.time() - self._markets_at < self.ttl:
            return len(self.ex.markets)
        path = os.path.join(self.cache_dir, f"{self.id}.json") if self.cache_dir else None
        if not force and path and os.path.exists(path) and time.time() - os.path.getmtime(path) < self.ttl:
            self.ex.set_markets(json.load(open(path)))
            self._markets_at = time.time()
            return len(self.ex.markets)
        self._call("", self.ex.load_markets, True)
        self._markets_at = time.time()
        if path:
            os.makedirs(self.cache_dir, exist_ok=True)
            json.dump(self.ex.markets, open(path, "w"), default=str)
        return len(self.ex.markets)

    def markets(self) -> list[Market]:
        self.load_markets()
        out = []
        for m in self.ex.markets.values():
            p, lim = m.get("precision") or {}, m.get("limits") or {}
            out.append(Market(self.id, m["symbol"], str(m.get("id")), m.get("base") or "", m.get("quote") or "",
                              m.get("type") or "", bool(m.get("spot")), m.get("active"), bool(m.get("contract")),
                              m.get("linear"), m.get("inverse"), m.get("settle"), _f(m.get("contractSize")), m.get("expiry"),
                              _f(p.get("price")), _f(p.get("amount")), getattr(self.ex, "precisionMode", None),
                              _f((lim.get("amount") or {}).get("min")), _f((lim.get("cost") or {}).get("min")),
                              _f((lim.get("price") or {}).get("min")), _f(m.get("maker")), _f(m.get("taker")), m.get("info") or {}))
        return out

    def spot_markets(self, active_only=True, include_unknown=False) -> list[Market]:
        """active_only: drop inactive. Markets whose status the exchange does not report (active=None) are
        excluded unless include_unknown (an unknown status is never assumed tradable)."""
        return [m for m in self.markets() if m.spot and not m.contract
                and (not active_only or m.active is True or (include_unknown and m.active is None))]

    def timeframes(self) -> list[str]:
        return sorted((getattr(self.ex, "timeframes", None) or {}).keys())

    # ---- health --------------------------------------------------------------------------
    def health(self) -> dict:
        """Server-time round trip (preferred) or markets load as fallback. clock_offset_ms = server - local midpoint."""
        if self.supports("fetchTime"):
            t0 = now_ms()
            st = self._call("fetchTime", self.ex.fetch_time)
            t1 = now_ms()
            return {"ok": True, "source": "fetch_time", "latency_ms": t1 - t0, "server_time_ms": int(st),
                    "clock_offset_ms": int(st) - (t0 + t1) // 2}
        t0 = time.perf_counter()
        n = self.load_markets(force=True)
        return {"ok": n > 0, "source": "load_markets", "latency_ms": (time.perf_counter() - t0) * 1000,
                "server_time_ms": None, "clock_offset_ms": None}

    # ---- market data ---------------------------------------------------------------------
    @staticmethod
    def _ticker(ex_id, t) -> Ticker:
        return Ticker(ex_id, t["symbol"], _f(t.get("bid")), _f(t.get("ask")), _f(t.get("bidVolume")), _f(t.get("askVolume")),
                      _f(t.get("last")), _f(t.get("baseVolume")), _f(t.get("quoteVolume")), t.get("timestamp"), now_ms(), t.get("info") or {})

    def ticker(self, symbol) -> Ticker:
        return self._ticker(self.id, self._call("fetchTicker", self.ex.fetch_ticker, symbol))

    def tickers(self, symbols=None) -> dict[str, Ticker]:
        r = self._call("fetchTickers", self.ex.fetch_tickers, symbols)     # one bulk call, not N polls
        return {s: self._ticker(self.id, t) for s, t in r.items()}

    def best_bid_ask(self, symbol) -> dict:
        t = self.ticker(symbol)
        if t.bid is None or t.ask is None:                 # fall back to a 1-level book instead of guessing
            ob = self.order_book(symbol, 1)
            return {"bid": ob.best_bid, "ask": ob.best_ask, "ts": ob.exchange_ts_ms, "source": "order_book"}
        return {"bid": (t.bid, t.bid_size), "ask": (t.ask, t.ask_size), "ts": t.exchange_ts_ms, "source": "ticker"}

    def order_book(self, symbol, limit=20) -> OrderBook:
        try:
            r = self._call("fetchOrderBook", self.ex.fetch_order_book, symbol, limit)
        except E.ConnError as ex:
            if ex.category != "exchange_error" or limit is None:    # e.g. bitfinex/htx reject unsupported depth values
                raise
            r = self._call("fetchOrderBook", self.ex.fetch_order_book, symbol, None)
        return OrderBook(self.id, symbol, [(float(p), float(s)) for p, s, *_ in r["bids"]], [(float(p), float(s)) for p, s, *_ in r["asks"]],
                         r.get("timestamp"), now_ms(), r.get("nonce"), "rest", r.get("info") or {})

    def trades(self, symbol, limit=50) -> list[Trade]:
        r = self._call("fetchTrades", self.ex.fetch_trades, symbol, None, limit)
        return [Trade(self.id, symbol, t.get("id"), t.get("side"), float(t["price"]), float(t["amount"]), t.get("timestamp"), t.get("info") or {}) for t in r]

    def ohlcv(self, symbol, timeframe="1h", limit=100, since=None) -> list[Candle]:
        if self.timeframes() and timeframe not in self.timeframes():
            raise E.ConnError("unsupported", f"{self.id} has no {timeframe} timeframe")
        r = self._call("fetchOHLCV", self.ex.fetch_ohlcv, symbol, timeframe, since, limit)
        return [Candle(self.id, symbol, timeframe, int(c[0]), float(c[1]), float(c[2]), float(c[3]), float(c[4]), float(c[5] or 0)) for c in r]

    def close(self):
        c = getattr(self.ex, "close", None)
        if callable(c):
            try:
                c()
            except Exception:
                pass


_POOL: dict[str, RestClient] = {}


def get_client(ex_id: str, **kw) -> RestClient:
    """Reuse one instance per exchange (rate-limiter state + pooled connections live on it)."""
    if ex_id not in _POOL:
        _POOL[ex_id] = RestClient(ex_id, **kw)
    return _POOL[ex_id]
