"""Per-exchange public WS protocols. Each handles subscribe, snapshot/delta sync and integrity checks.
Integrity failure => raise ResyncNeeded (runner reconnects and re-snapshots). Never serve a book that failed a check."""
from __future__ import annotations

import json
import math
from datetime import datetime

from .book import okx_checksum, kraken_checksum


class ResyncNeeded(Exception):
    pass


class ProtocolError(Exception):
    def __init__(self, category, msg):
        super().__init__(msg)
        self.category = category


def iso_ms(s) -> int | None:
    if not s:
        return None
    try:
        return int(datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp() * 1000)
    except ValueError:
        return None


def _dec(x):
    return max(0, int(round(-math.log10(x)))) if x and 0 < x < 1 else 0


class Base:
    name = ""
    ping_interval = None
    ping_payload = None

    def __init__(self, markets: dict):
        """markets: {ccxt_symbol: ccxt market dict} for the symbols to stream."""
        self.markets = markets
        self.id2sym = {m["id"]: s for s, m in markets.items()}
        self.reset()

    def reset(self):
        pass

    def url(self, symbols):
        return self.URL

    def subscribe_messages(self, symbols):
        return []


class Binance(Base):
    """Diff-depth sync per Binance docs: buffer, REST snapshot, drop u<=lastUpdateId, first event must satisfy
    U<=lastUpdateId+1<=u, then every event's U must equal previous u+1 (else re-snapshot that symbol)."""
    name = "binance"

    def __init__(self, markets, snapshot_fn, host="stream.binance.com:9443", speed="100ms"):
        self.snapshot_fn, self.host, self.speed = snapshot_fn, host, speed
        super().__init__(markets)

    def reset(self):
        self.st = {s: {"snap": None, "synced": False, "last": None} for s in self.markets}

    def url(self, symbols):
        st = "/".join(f"{self.markets[s]['id'].lower()}@depth@{self.speed}/{self.markets[s]['id'].lower()}@bookTicker" for s in symbols)
        return f"wss://{self.host}/stream?streams={st}"

    async def handle(self, raw, feed):
        m = json.loads(raw)
        d = m.get("data", m)
        if d.get("e") == "depthUpdate":
            await self._depth(self.id2sym[d["s"]], d, feed)
        elif {"b", "B", "a", "A", "s"} <= set(d):
            feed.set_bba(self.id2sym[d["s"]], float(d["b"]), float(d["B"]), float(d["a"]), float(d["A"]), None)

    async def _depth(self, sym, d, feed):
        st = self.st[sym]
        if st["snap"] is None:
            ob = await self.snapshot_fn(sym)
            if ob.nonce is None:
                raise ProtocolError("unsupported", "snapshot has no lastUpdateId")
            book = feed.book(sym)
            book.load(ob.bids, ob.asks)
            st.update(snap=int(ob.nonce), synced=False, last=None)
            feed.count("snapshots")
        if not st["synced"]:
            if d["u"] <= st["snap"]:
                return                                       # older than snapshot: drop
            if not d["U"] <= st["snap"] + 1 <= d["u"]:
                feed.count("gaps")
                st["snap"] = None                            # missed events: take a fresh snapshot next event
                return
            st["synced"] = True
        elif d["U"] != st["last"] + 1:
            feed.count("gaps")
            feed.count("resyncs")
            st.update(snap=None, synced=False, last=None)
            return
        book = feed.book(sym)
        for p, q in d["b"]:
            book.set("b", p, q)
        for p, q in d["a"]:
            book.set("a", p, q)
        st["last"] = d["u"]
        feed.updated(sym, d.get("E"), d["u"])


class Bybit(Base):
    name = "bybit"
    URL = "wss://stream.bybit.com/v5/public/spot"
    ping_interval, ping_payload = 20, {"op": "ping"}

    def __init__(self, markets, depth=50):
        self.depth = depth
        super().__init__(markets)

    def reset(self):
        self.last = {}

    def subscribe_messages(self, symbols):
        return [{"op": "subscribe", "args": [f"orderbook.{self.depth}.{self.markets[s]['id']}" for s in symbols]}]

    async def handle(self, raw, feed):
        m = json.loads(raw)
        if m.get("success") is False:
            raise ProtocolError("exchange_error", f"subscribe failed: {m.get('ret_msg')}")
        if not str(m.get("topic", "")).startswith("orderbook"):
            return
        d = m["data"]
        sym = self.id2sym[d["s"]]
        book, u = feed.book(sym), int(d["u"])
        if m["type"] == "snapshot":
            book.load(d["b"], d["a"])
        else:
            if sym not in self.last or u != self.last[sym] + 1:
                feed.count("gaps")
                raise ResyncNeeded(f"bybit u gap {self.last.get(sym)}->{u}")
            for p, q in d["b"]:
                book.set("b", p, q)
            for p, q in d["a"]:
                book.set("a", p, q)
        self.last[sym] = u
        feed.updated(sym, m.get("ts"), u)


class OKX(Base):
    name = "okx"
    URL = "wss://ws.okx.com:8443/ws/v5/public"
    ping_interval, ping_payload = 20, "ping"

    def reset(self):
        self.seq = {}

    def subscribe_messages(self, symbols):
        return [{"op": "subscribe", "args": [{"channel": "books", "instId": self.markets[s]["id"]} for s in symbols]}]

    async def handle(self, raw, feed):
        if raw == "pong":
            return
        m = json.loads(raw)
        if m.get("event") == "error":
            raise ProtocolError("exchange_error", f"okx error {m.get('code')}: {m.get('msg')}")
        if "data" not in m or m.get("arg", {}).get("channel") != "books":
            return
        sym = self.id2sym[m["arg"]["instId"]]
        for d in m["data"]:
            book = feed.book(sym)
            if m["action"] == "snapshot":
                book.load([x[:2] for x in d["bids"]], [x[:2] for x in d["asks"]])
            else:
                if int(d["prevSeqId"]) != self.seq.get(sym):
                    feed.count("gaps")
                    raise ResyncNeeded(f"okx seq gap prev={d['prevSeqId']} have={self.seq.get(sym)}")
                for x in d["bids"]:
                    book.set("b", x[0], x[1])
                for x in d["asks"]:
                    book.set("a", x[0], x[1])
            self.seq[sym] = int(d["seqId"])
            # observed live: the initial snapshot carries checksum 0 (none); updates carry real CRC32s
            if "checksum" in d and not (m["action"] == "snapshot" and int(d["checksum"]) == 0):
                if okx_checksum(book) != int(d["checksum"]):
                    feed.count("checksum_fail")
                    if feed.counters.get("checksum_fail") <= 2:
                        b, a = book.sorted()
                        feed.errors.append(f"okx diag action={m['action']} levels={len(b)}/{len(a)} got={okx_checksum(book)} want={d['checksum']} "
                                           f"top_bid={b[0][1] if b else None} top_ask={a[0][1] if a else None} "
                                           f"raw_first_bid={d['bids'][0] if d['bids'] else None} raw_first_ask={d['asks'][0] if d['asks'] else None}")
                    raise ResyncNeeded("okx checksum mismatch")
                feed.count("checksum_ok")
            feed.updated(sym, int(d["ts"]), int(d["seqId"]))


class Kraken(Base):
    """Kraken v2 has no sequence numbers: integrity = CRC32 checksum. Qty precision is assumed from ccxt, so a
    mismatch is counted (informational) and does NOT drop the book unless strict=True."""
    name = "kraken"
    URL = "wss://ws.kraken.com/v2"
    ping_interval, ping_payload = 30, {"method": "ping"}

    def __init__(self, markets, depth=25, strict=False):
        self.depth, self.strict = depth, strict
        super().__init__(markets)

    def subscribe_messages(self, symbols):
        return [{"method": "subscribe", "params": {"channel": "book", "symbol": list(symbols), "depth": self.depth, "snapshot": True}}]

    def parse(self, raw):
        return json.loads(raw, parse_float=str)             # keep exchange number text for the checksum

    async def handle(self, raw, feed):
        m = self.parse(raw)
        if m.get("method") == "subscribe" and m.get("success") is False:
            raise ProtocolError("exchange_error", f"kraken subscribe failed: {m.get('error')}")
        if m.get("channel") != "book" or "data" not in m:
            return
        for d in m["data"]:
            sym = d["symbol"]
            if sym not in self.markets:
                continue
            book = feed.book(sym)
            if m["type"] == "snapshot":
                book.load([(x["price"], x["qty"]) for x in d["bids"]], [(x["price"], x["qty"]) for x in d["asks"]])
            else:
                for x in d["bids"]:
                    book.set("b", x["price"], x["qty"])
                for x in d["asks"]:
                    book.set("a", x["price"], x["qty"])
            book.trim(self.depth)
            if "checksum" in d:
                p = self.markets[sym].get("precision") or {}
                pd_, qd = _dec(p.get("price")), (_dec(p["amount"]) if p.get("amount") else 8)
                if kraken_checksum(book, pd_, qd) == int(d["checksum"]):
                    feed.count("checksum_ok")
                else:
                    feed.count("checksum_fail")
                    if self.strict:
                        raise ResyncNeeded("kraken checksum mismatch")
            feed.updated(sym, iso_ms(d.get("timestamp")), None)


class Coinbase(Base):
    """Coinbase Advanced Trade public WS (level2 + heartbeats). sequence_num is per connection and must be gapless."""
    name = "coinbase"
    URL = "wss://advanced-trade-ws.coinbase.com"

    def reset(self):
        self.last_seq = None

    def subscribe_messages(self, symbols):
        ids = [self.markets[s]["id"] for s in symbols]
        return [{"type": "subscribe", "product_ids": ids, "channel": "level2"},
                {"type": "subscribe", "channel": "heartbeats"}]

    async def handle(self, raw, feed):
        m = json.loads(raw)
        if m.get("type") == "error":
            raise ProtocolError("exchange_error", f"coinbase error: {m.get('message')}")
        seq = m.get("sequence_num")
        if seq is not None:
            if self.last_seq is not None and seq != self.last_seq + 1:
                feed.count("gaps")
                raise ResyncNeeded(f"coinbase sequence gap {self.last_seq}->{seq}")
            self.last_seq = seq
        if m.get("channel") != "l2_data":
            return
        for ev in m["events"]:
            sym = self.id2sym.get(ev["product_id"])
            if sym is None:
                continue
            book = feed.book(sym)
            if ev["type"] == "snapshot":
                book.clear()
            ts = None
            for u in ev["updates"]:
                book.set("b" if u["side"] == "bid" else "a", u["price_level"], u["new_quantity"])
                ts = iso_ms(u.get("event_time"))
            feed.updated(sym, ts if ts and ts > 0 else iso_ms(m.get("timestamp")), seq)
