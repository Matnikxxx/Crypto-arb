import asyncio
import json
import zlib

import ccxt
import pytest

from cryptoconn import config as C, connectivity as CN, errors as E, registry, symbols as S
from cryptoconn.models import Market, OrderBook, now_ms
from cryptoconn.rest import RestClient
from cryptoconn.ws.book import Book, kraken_checksum, okx_checksum
from cryptoconn.ws.protocols import Binance, Bybit, Coinbase, Kraken, OKX, ProtocolError, ResyncNeeded
from cryptoconn.ws.runner import WsFeed


def mkt(symbol="BTC/USDT", base="BTC", quote="USDT", **kw):
    m = {"id": symbol.replace("/", ""), "symbol": symbol, "base": base, "quote": quote, "type": "spot", "spot": True, "contract": False,
         "active": True, "precision": {"price": 0.01, "amount": 0.0001}, "limits": {"amount": {"min": 0.0001}, "cost": {"min": 5}, "price": {}},
         "maker": 0.001, "taker": 0.001, "info": {"native": 1}, **kw}
    return m


class FakeEx:
    """Minimal ccxt-like exchange with scripted failures."""
    precisionMode, rateLimit, timeframes = 4, 100, {"1m": "1", "1h": "60"}

    def __init__(self, markets=None, script=None):
        self.has = {"fetchTime": True, "fetchTicker": True, "fetchTickers": True, "fetchOrderBook": True, "fetchTrades": True, "fetchOHLCV": True}
        self.markets = None
        self._m = markets or {"BTC/USDT": mkt()}
        self.script, self.n = script or {}, {}

    def _maybe_fail(self, name):
        self.n[name] = self.n.get(name, 0) + 1
        errs = self.script.get(name, [])
        if self.n[name] <= len(errs) and errs[self.n[name] - 1]:
            raise errs[self.n[name] - 1]

    def load_markets(self, reload=False):
        self._maybe_fail("load_markets")
        self.markets = self._m
        return self.markets

    def set_markets(self, m):
        self.markets = m

    def fetch_time(self):
        self._maybe_fail("fetch_time")
        return now_ms() + 50

    def fetch_ticker(self, s):
        self._maybe_fail("fetch_ticker")
        return {"symbol": s, "bid": "100.0", "ask": 100.5, "bidVolume": 2, "askVolume": 3, "last": 100.2, "baseVolume": 10, "quoteVolume": 1000, "timestamp": None, "info": {"x": 1}}

    def fetch_tickers(self, syms=None):
        return {s: self.fetch_ticker(s) for s in (syms or ["BTC/USDT"])}

    def fetch_order_book(self, s, limit=None):
        self._maybe_fail("fetch_order_book")
        return {"bids": [[100, 1], [99.5, 2]], "asks": [[100.5, 1], [101, 4]], "timestamp": now_ms(), "nonce": 77, "info": {}}

    def fetch_trades(self, s, since=None, limit=None):
        return [{"id": "1", "side": "buy", "price": 100, "amount": 0.1, "timestamp": now_ms(), "info": {}}]

    def fetch_ohlcv(self, s, tf, since=None, limit=None):
        self._maybe_fail("fetch_ohlcv")
        return [[1000, 1, 2, 0.5, 1.5, 10], [2000, 1.5, 2, 1, 1.2, 5]]


def client(**kw):
    sl = []
    fe = kw.pop("ex", None) or FakeEx(script=kw.pop("script", None))
    c = RestClient("fake", exchange=fe, sleep=lambda s: sl.append(s), backoff=0.5, **kw)
    c.sleeps = sl
    return c


# ---- initialisation / registry / config ----------------------------------------------------
def test_registry_discovers_ccxt_exchanges_and_flags_native_ws():
    r = {x["id"]: x for x in registry.discover()}
    assert len(r) > 50 and r["binance"]["native_ws_adapter"] and not r["kucoin"]["native_ws_adapter"]
    assert "fetchOrderBook" in r["kraken"]["declared"]


def test_real_ccxt_instance_reused_and_pooled():
    from cryptoconn.rest import get_client
    a, b = get_client("kraken"), get_client("kraken")
    assert a is b and a.ex.enableRateLimit and a.ex.session.get_adapter("https://x").poolmanager is not None


def test_config_enable_disable_and_env(monkeypatch, tmp_path):
    c = C.load()
    assert {"binance", "okx", "kraken", "coinbase", "kucoin", "gate", "bitget", "bitstamp", "mexc"} <= set(c["exchanges"])
    assert "whitebit" not in c["exchanges"] and "whitebit" in c["all"] and "bybit" not in c["exchanges"]
    assert list(C.load(only=["okx"])["exchanges"]) == ["okx"]
    assert "binance" not in C.load(exclude=["binance"])["exchanges"]
    monkeypatch.setenv("CRYPTO_EXCHANGES_DISABLED", "kraken,okx")
    assert "kraken" not in C.load()["exchanges"]


# ---- markets / normalisation -------------------------------------------------------------
def test_market_discovery_spot_identification_and_precision():
    ms = {"BTC/USDT": mkt(), "BTC/USDT:USDT": mkt("BTC/USDT:USDT", type="swap", spot=False, contract=True, linear=True, settle="USDT", contractSize=1),
          "OLD/USDT": mkt("OLD/USDT", "OLD", active=False), "UNK/USDT": mkt("UNK/USDT", "UNK", active=None)}
    c = client(ex=FakeEx(ms))
    assert c.load_markets() == 4
    spot = c.spot_markets()
    assert [m.symbol for m in spot] == ["BTC/USDT"]                       # derivatives, inactive, unknown-status excluded
    assert len(c.spot_markets(active_only=False)) == 3
    m = spot[0]
    assert m.price_precision == 0.01 and m.min_cost == 5 and m.min_amount == 0.0001 and m.raw == {"native": 1}
    assert c.timeframes() == ["1h", "1m"]


def test_markets_cached_ttl(tmp_path):
    fe = FakeEx()
    c = client(ex=fe, cache_dir=str(tmp_path))
    c.load_markets(); c.load_markets()
    assert fe.n["load_markets"] == 1
    c2 = client(ex=FakeEx(), cache_dir=str(tmp_path))                     # new process: disk cache
    c2.load_markets()
    assert c2.ex.n.get("load_markets", 0) == 0


def test_symbol_equivalence_rules():
    def M(ex, sym, base, quote, **kw):
        d = dict(exchange=ex, symbol=sym, id=sym, base=base, quote=quote, type="spot", spot=True, active=True)
        d.update(kw)
        return Market(**d)
    by = {"binance": [M("binance", "BTC/USDT", "BTC", "USDT"), M("binance", "BTC/USD", "BTC", "USD")],
          "kraken": [M("kraken", "BTC/USDT", "XBT", "USDT"), M("kraken", "BTC/USD", "XBT", "USD", active=None)],
          "okx": [M("okx", "BTC/USDT", "BTC", "USDT"),
                  M("okx", "BTC/USDT:USDT", "BTC", "USDT", type="swap", spot=False, contract=True, linear=True, settle="USDT", contract_size=1.0)]}
    g = S.equivalence_groups(by)
    assert list(g) == [("BTC", "USDT", "spot")] and set(g[("BTC", "USDT", "spot")]) == {"binance", "kraken", "okx"}   # XBT==BTC; USD not merged with USDT; unknown-status excluded; swap excluded
    g2 = S.equivalence_groups(by, require_active=False)
    assert ("BTC", "USD", "spot") in g2
    lin = M("a", "x", "BTC", "USDT", type="swap", spot=False, contract=True, linear=True, settle="USDT", contract_size=1.0)
    inv = M("b", "y", "BTC", "USD", type="swap", spot=False, contract=True, linear=False, inverse=True, settle="BTC", contract_size=100.0)
    assert S.market_key(lin) != S.market_key(inv)
    assert S.canon_asset("xbt") == "BTC" and S.canon_asset("USDT") == "USDT"


def test_ticker_normalisation_keeps_raw_and_does_not_invent_timestamp():
    t = client().ticker("BTC/USDT")
    assert (t.bid, t.ask, t.bid_size) == (100.0, 100.5, 2.0) and t.exchange_ts_ms is None and t.raw == {"x": 1} and t.local_ts_ms
    assert t.spread_bps == pytest.approx(50.0)


def test_order_book_normalisation_depth_and_nonce():
    b = client().order_book("BTC/USDT", 2)
    assert b.bids[0] == (100.0, 1.0) and b.nonce == 77 and not b.crossed and b.source == "rest"
    assert b.depth(2)["asks"][1] == (101.0, 4.0, 5.0)


def test_best_bid_ask_falls_back_to_order_book():
    class NoBba(FakeEx):
        def fetch_ticker(self, s):
            return {"symbol": s, "bid": None, "ask": None, "last": 1, "info": {}}
    r = client(ex=NoBba()).best_bid_ask("BTC/USDT")
    assert r["source"] == "order_book" and r["bid"] == (100.0, 1.0)


def test_historical_candles_and_timeframe_check():
    c = client()
    k = c.ohlcv("BTC/USDT", "1h", 2)
    assert [x.ts_ms for x in k] == [1000, 2000] and k[0].low <= k[0].high
    with pytest.raises(E.ConnError) as e:
        c.ohlcv("BTC/USDT", "3m")
    assert e.value.category == "unsupported"


def test_health_clock_offset():
    h = client().health()
    assert h["ok"] and h["source"] == "fetch_time" and 0 <= h["clock_offset_ms"] < 500 + 100


# ---- reliability -------------------------------------------------------------------------
def test_rate_limit_retried_with_longer_backoff():
    c = client(script={"fetch_ticker": [ccxt.RateLimitExceeded("429 too many"), ccxt.RateLimitExceeded("429"), None]}, retries=3)
    assert c.ticker("BTC/USDT").last == 100.2
    assert c.retries_used == 2 and c.sleeps[1] > c.sleeps[0] >= 1.5


def test_network_failure_retries_then_raises_classified():
    c = client(script={"fetch_ticker": [ccxt.NetworkError("down")] * 5}, retries=2)
    with pytest.raises(E.ConnError) as e:
        c.ticker("BTC/USDT")
    assert e.value.category == "network" and c.ex.n["fetch_ticker"] == 3
    c2 = client(script={"fetch_ticker": [ccxt.RequestTimeout("t"), None]})
    assert c2.ticker("BTC/USDT").bid == 100.0


def test_non_retryable_errors_fail_fast_and_classify():
    for exc, cat in [(ccxt.ExchangeError("451 Service unavailable from a restricted location"), "restricted"),
                     (ccxt.RateLimitExceeded("403 Forbidden The Amazon CloudFront distribution is configured to block access from your country"), "restricted"),
                     (ccxt.RateLimitExceeded("429 too many requests"), "rate_limit"),
                     (ccxt.BadSymbol("bad"), "bad_symbol"), (ccxt.AuthenticationError("key required"), "requires_auth"),
                     (ccxt.NotSupported("x"), "unsupported"), (ccxt.ExchangeNotAvailable("maintenance"), "exchange_unavailable"),
                     (ccxt.ExchangeError("boom"), "exchange_error")]:
        assert E.classify(exc) == cat
    c = client(script={"fetch_ticker": [ccxt.ExchangeError("451 restricted location")] * 4}, retries=3)
    with pytest.raises(E.ConnError) as e:
        c.ticker("BTC/USDT")
    assert e.value.category == "restricted" and c.ex.n["fetch_ticker"] == 1


def test_unsupported_capability_not_called():
    fe = FakeEx()
    fe.has["fetchTickers"] = False
    with pytest.raises(E.ConnError) as e:
        client(ex=fe).tickers()
    assert e.value.category == "unsupported" and "fetch_tickers" not in fe.n


# ---- connectivity test report logic -------------------------------------------------------
def test_connectivity_connected_only_after_live_steps_pass():
    cfg = C.load()["exchanges"]["kucoin"]
    r = CN.test_rest("kucoin", cfg, client())
    assert r["status"] == "connected" and r["spot_pairs"] == 1 and r["steps"]["order_book"]["ok"]
    bad = client(script={"load_markets": [ccxt.ExchangeError("451 restricted location")] * 5}, retries=0)
    r2 = CN.test_rest("binance", cfg, bad)
    assert r2["status"] == "restricted" and r2["steps"]["markets"]["category"] == "restricted"
    part = client(script={"fetch_ohlcv": [ccxt.ExchangeError("boom")] * 5}, retries=0)
    assert CN.test_rest("x", cfg, part)["status"] == "partial"


# ---- order-book integrity: books, checksums, protocols --------------------------------------
class Feed:
    def __init__(self):
        self.books, self.c, self.upd, self.bba, self.errors = {}, {}, [], {}, []
        self.counters = self.c

    def book(self, s):
        return self.books.setdefault(s, Book())

    def count(self, k, n=1):
        self.c[k] = self.c.get(k, 0) + n

    def updated(self, s, ts, nonce):
        self.upd.append((s, ts, nonce))

    def set_bba(self, *a):
        self.bba[a[0]] = a


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def test_okx_checksum_matches_reference_algorithm_and_detects_corruption():
    b = Book()
    b.load([("100.1", "1.5"), ("100.0", "2")], [("100.2", "3"), ("100.3", "0.5")])
    expect = zlib.crc32(b"100.1:1.5:100.2:3:100.0:2:100.3:0.5")
    expect = expect - 2 ** 32 if expect >= 2 ** 31 else expect
    assert okx_checksum(b) == expect
    b.set("b", "100.1", "9")
    assert okx_checksum(b) != expect


def okx_msg(action, bids, asks, prev, seq, book=None):
    d = {"bids": bids, "asks": asks, "ts": str(now_ms()), "prevSeqId": prev, "seqId": seq}
    if book is not None:
        d["checksum"] = book
    return json.dumps({"arg": {"channel": "books", "instId": "BTC-USDT"}, "action": action, "data": [d]})


def test_okx_snapshot_delta_sequence_and_checksum():
    p, f = OKX({"BTC/USDT": {"id": "BTC-USDT"}}), Feed()
    ref = Book()
    ref.load([("100", "1")], [("101", "1")])
    run(p.handle(okx_msg("snapshot", [["100", "1", "0", "1"]], [["101", "1", "0", "1"]], -1, 10, okx_checksum(ref)), f))
    ref.set("b", "100", "2")
    run(p.handle(okx_msg("update", [["100", "2", "0", "1"]], [], 10, 11, okx_checksum(ref)), f))
    assert f.c["checksum_ok"] == 2 and f.books["BTC/USDT"].bids[100.0] == ("100", "2")
    with pytest.raises(ResyncNeeded):                                    # sequence gap
        run(p.handle(okx_msg("update", [], [], 99, 100), f))
    p3, f3 = OKX({"BTC/USDT": {"id": "BTC-USDT"}}), Feed()                # live behaviour: snapshot checksum 0 = not provided
    run(p3.handle(okx_msg("snapshot", [["100", "1", "0", "1"]], [["101", "1", "0", "1"]], -1, 10, 0), f3))
    run(p3.handle(okx_msg("update", [["100", "2", "0", "1"]], [], 10, 11, 0), f3))   # checksum 0 = not provided
    assert "checksum_fail" not in f3.c
    with pytest.raises(ResyncNeeded):                                    # a real but wrong checksum is still fatal
        run(p3.handle(okx_msg("update", [["100", "3", "0", "1"]], [], 11, 12, 777), f3))
    p2, f2 = OKX({"BTC/USDT": {"id": "BTC-USDT"}}), Feed()
    with pytest.raises(ResyncNeeded):                                    # bad checksum
        run(p2.handle(okx_msg("snapshot", [["100", "1", "0", "1"]], [["101", "1", "0", "1"]], -1, 10, 12345), f2))   # nonzero => verified
    assert f2.c["checksum_fail"] == 1
    with pytest.raises(ProtocolError):
        run(p.handle(json.dumps({"event": "error", "code": "60012", "msg": "bad"}), f))


def test_bybit_snapshot_delta_and_gap():
    p, f = Bybit({"BTC/USDT": {"id": "BTCUSDT"}}), Feed()
    snap = {"topic": "orderbook.50.BTCUSDT", "type": "snapshot", "ts": 1, "data": {"s": "BTCUSDT", "b": [["100", "1"]], "a": [["101", "1"]], "u": 5}}
    run(p.handle(json.dumps(snap), f))
    d = {"topic": "orderbook.50.BTCUSDT", "type": "delta", "ts": 2, "data": {"s": "BTCUSDT", "b": [["100", "0"], ["99", "3"]], "a": [], "u": 6}}
    run(p.handle(json.dumps(d), f))
    assert list(f.books["BTC/USDT"].bids) == [99.0]
    d["data"]["u"] = 9
    with pytest.raises(ResyncNeeded):
        run(p.handle(json.dumps(d), f))
    assert f.c["gaps"] == 1
    run(p.handle(json.dumps({"op": "pong"}), f))
    with pytest.raises(ProtocolError):
        run(p.handle(json.dumps({"success": False, "ret_msg": "handler not found"}), f))


def test_coinbase_sequence_and_book():
    p, f = Coinbase({"BTC/USD": {"id": "BTC-USD"}}), Feed()

    def m(seq, typ, ups, ch="l2_data"):
        return json.dumps({"channel": ch, "timestamp": "2024-01-01T00:00:00Z", "sequence_num": seq,
                           "events": [{"type": typ, "product_id": "BTC-USD", "updates": [{"side": s, "event_time": "2024-01-01T00:00:00Z", "price_level": px, "new_quantity": q} for s, px, q in ups]}]})
    run(p.handle(m(0, "snapshot", [("bid", "100", "1"), ("offer", "101", "2")]), f))
    run(p.handle(m(1, "update", [("bid", "100", "0"), ("bid", "99", "5")]), f))
    assert list(f.books["BTC/USD"].bids) == [99.0] and f.upd[-1][1] == 1704067200000
    with pytest.raises(ResyncNeeded):
        run(p.handle(m(5, "update", []), f))


def test_kraken_snapshot_update_trim_checksum_counted():
    mk_ = {"BTC/USD": {"id": "BTC/USD", "precision": {"price": 0.1, "amount": 1e-8}}}
    p, f = Kraken(mk_, depth=2), Feed()
    ref = Book()
    ref.load([("100.0", "1.00000000"), ("99.5", "2.00000000")], [("100.5", "1.00000000")])
    chk = kraken_checksum(ref, 1, 8)
    snap = f'{{"channel":"book","type":"snapshot","data":[{{"symbol":"BTC/USD","bids":[{{"price":100.0,"qty":1.00000000}},{{"price":99.5,"qty":2.00000000}}],"asks":[{{"price":100.5,"qty":1.00000000}}],"checksum":{chk},"timestamp":"2024-01-01T00:00:00.000000Z"}}]}}'
    run(p.handle(snap, f))
    assert f.c.get("checksum_ok") == 1 and f.upd[-1][1] == 1704067200000
    upd = '{"channel":"book","type":"update","data":[{"symbol":"BTC/USD","bids":[{"price":99.0,"qty":3.0},{"price":98.0,"qty":1.0}],"asks":[],"checksum":1,"timestamp":"2024-01-01T00:00:01.000000Z"}]}'
    run(p.handle(upd, f))
    assert len(f.books["BTC/USD"].bids) == 2 and f.c["checksum_fail"] == 1       # trimmed to depth; informational mismatch counted
    run(p.handle('{"channel":"heartbeat"}', f))


def test_binance_snapshot_sync_algorithm():
    async def snap(sym):
        return OrderBook("binance", sym, [(100.0, 1.0)], [(101.0, 1.0)], None, now_ms(), nonce=100)
    p, f = Binance({"BTC/USDT": {"id": "BTCUSDT"}}, snap), Feed()

    def ev(U, u, b=(), a=()):
        return json.dumps({"stream": "btcusdt@depth@100ms", "data": {"e": "depthUpdate", "E": now_ms(), "s": "BTCUSDT", "U": U, "u": u, "b": [list(x) for x in b], "a": [list(x) for x in a]}})
    run(p.handle(ev(90, 99), f))                                         # entirely before snapshot: dropped
    assert not f.upd
    run(p.handle(ev(95, 101, b=[("100", "5")]), f))                      # U<=100+1<=u: first valid event
    assert f.books["BTC/USDT"].bids[100.0][1] == "5"
    run(p.handle(ev(102, 103, a=[("101", "0")]), f))
    assert not f.books["BTC/USDT"].asks
    run(p.handle(ev(110, 111), f))                                       # gap: state reset, no corrupt apply
    assert f.c["gaps"] == 1 and p.st["BTC/USDT"]["snap"] is None
    run(p.handle(json.dumps({"stream": "x", "data": {"u": 1, "s": "BTCUSDT", "b": "99", "B": "2", "a": "101", "A": "3"}}), f))
    assert f.bba["BTC/USDT"][1] == 99.0
    assert p.url(["BTC/USDT"]).startswith("wss://stream.binance.com:9443/stream?streams=btcusdt@depth@100ms")


def test_stale_orderbook_detection():
    ob = OrderBook("x", "BTC/USDT", [(1.0, 1.0)], [(2.0, 1.0)], None, now_ms() - 30_000)
    assert ob.is_stale(10_000) and not ob.is_stale(60_000) and ob.age_ms() >= 30_000
    assert OrderBook("x", "s", [(2.0, 1)], [(1.0, 1)], None, now_ms()).crossed


# ---- websocket runner: reconnect, stale, restriction, ping -------------------------------------
class FakeWS:
    def __init__(self, msgs, then="hang"):
        self.msgs, self.then, self.sent = list(msgs), then, []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def send(self, m):
        self.sent.append(m)

    async def recv(self):
        if self.msgs:
            m = self.msgs.pop(0)
            if isinstance(m, Exception):
                raise m
            return m
        if self.then == "close":
            raise ConnectionError("closed")
        await asyncio.sleep(3600)


def bybit_feed(sessions, **kw):
    it = iter(sessions)
    sleeps = []

    def connect(url, **k):
        s = next(it, None) or FakeWS([])
        if isinstance(s, Exception):
            raise s
        return s

    async def sleep(d):
        sleeps.append(d)
        await asyncio.sleep(d)
    kw.setdefault("backoff", (0.01, 0.04))
    feed = WsFeed("bybit", Bybit({"BTC/USDT": {"id": "BTCUSDT"}}), ["BTC/USDT"], connect=connect, sleep=sleep, **kw)
    feed.sleeps = sleeps
    return feed


SNAP = json.dumps({"topic": "orderbook.50.BTCUSDT", "type": "snapshot", "ts": now_ms(), "data": {"s": "BTCUSDT", "b": [["100", "1"]], "a": [["101", "1"]], "u": 1}})


def test_ws_reconnects_with_exponential_capped_backoff():
    feed = bybit_feed([FakeWS([SNAP], then="close")] * 4)
    run(feed.run(duration=0.8))
    assert feed.counters["connects"] >= 4 and feed.counters["reconnects"] >= 3
    s = feed.sleeps
    assert s[1] > s[0] and all(x <= 0.04 * 1.2 + 1e-9 for x in s)              # doubles, capped (+jitter)


def test_ws_stale_detection_forces_reconnect():
    feed = bybit_feed([FakeWS([SNAP]), FakeWS([SNAP])], stale_after=0.05)
    run(feed.run(duration=0.5))
    assert feed.counters.get("stale_events", 0) >= 1 and feed.counters["connects"] >= 2


def test_ws_sequence_gap_triggers_resync_not_bad_data():
    gap = json.dumps({"topic": "orderbook.50.BTCUSDT", "type": "delta", "ts": 1, "data": {"s": "BTCUSDT", "b": [["100", "9"]], "a": [], "u": 50}})
    feed = bybit_feed([FakeWS([SNAP, gap]), FakeWS([SNAP])])
    run(feed.run(duration=0.4))
    assert feed.counters["resyncs"] == 1 and feed.counters["gaps"] == 1
    assert feed.books["BTC/USDT"].bids[100.0][1] == "1"                   # corrupt delta never applied


def test_ws_geo_restriction_stops_retrying():
    class Resp:
        status_code = 451

    class InvalidStatus(Exception):
        response = Resp()
    feed = bybit_feed([InvalidStatus("HTTP 451"), FakeWS([SNAP])])
    run(feed.run(duration=5))
    assert feed.status == "restricted" and feed.counters.get("connects", 0) == 0


def test_ws_app_ping_and_bounded_runtime():
    w = FakeWS([SNAP])
    feed = bybit_feed([w], stale_after=1000)
    feed.proto.ping_interval = 0.05
    run(feed.run(duration=0.3))
    assert any("ping" in s for s in w.sent if isinstance(s, str)) and feed.status == "done"


def test_ws_snapshot_api_hides_stale_and_crossed():
    feed = bybit_feed([FakeWS([SNAP])])
    run(feed.run(duration=0.2))
    feed.local_ts["BTC/USDT"] = now_ms()
    feed.books["BTC/USDT"] = Book()
    feed.books["BTC/USDT"].load([("100", "1")], [("101", "1")])
    assert feed.snapshot("BTC/USDT").source == "ws"
    feed.local_ts["BTC/USDT"] = now_ms() - 60_000
    assert feed.snapshot("BTC/USDT") is None
    feed.local_ts["BTC/USDT"] = now_ms()
    feed.books["BTC/USDT"].load([("102", "1")], [("101", "1")])
    assert feed.snapshot("BTC/USDT") is None


def test_workflow_manual_only_no_secrets():
    import yaml
    t = open(".github/workflows/crypto-connectivity.yml").read()
    wf = yaml.safe_load(t)
    assert set(wf.get("on") or wf.get(True)) == {"workflow_dispatch"} and "secrets." not in t
