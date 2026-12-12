from __future__ import annotations

import zlib
from decimal import Decimal

from ..models import OrderBook, now_ms


class Book:
    """Price-level book that keeps the exchange's ORIGINAL price/size strings (needed for checksums)."""

    def __init__(self):
        self.bids: dict[float, tuple[str, str]] = {}
        self.asks: dict[float, tuple[str, str]] = {}

    def clear(self):
        self.bids.clear()
        self.asks.clear()

    def set(self, side: str, price, size):
        d = self.bids if side == "b" else self.asks
        ps, ss = str(price), str(size)
        if float(ss) == 0:
            d.pop(float(ps), None)
        else:
            d[float(ps)] = (ps, ss)

    def load(self, bids, asks):
        self.clear()
        for p, s in bids:
            self.set("b", p, s)
        for p, s in asks:
            self.set("a", p, s)

    def sorted(self):
        return (sorted(self.bids.items(), reverse=True), sorted(self.asks.items()))

    def trim(self, n):
        b, a = self.sorted()
        for p, _ in b[n:]:
            del self.bids[p]
        for p, _ in a[n:]:
            del self.asks[p]

    @property
    def crossed(self):
        return bool(self.bids and self.asks and max(self.bids) >= min(self.asks))

    def best(self):
        return (max(self.bids) if self.bids else None, min(self.asks) if self.asks else None)

    def to_orderbook(self, exchange, symbol, depth, exchange_ts, local_ts, nonce) -> OrderBook:
        b, a = self.sorted()
        return OrderBook(exchange, symbol, [(p, float(v[1])) for p, v in b[:depth]], [(p, float(v[1])) for p, v in a[:depth]],
                         exchange_ts, local_ts or now_ms(), nonce, "ws")


def okx_string(book: Book) -> str:
    b, a = book.sorted()
    parts = []
    for i in range(25):
        if i < len(b):
            parts += list(b[i][1])
        if i < len(a):
            parts += list(a[i][1])
    return ":".join(parts)


def okx_checksum(book: Book) -> int:
    """OKX: crc32 over 'bidPx:bidSz:askPx:askSz:...' of the top 25 levels, original strings, signed int32."""
    c = zlib.crc32(okx_string(book).encode())
    return c - 2 ** 32 if c >= 2 ** 31 else c


def _kfmt(x, dec):
    s = f"{Decimal(str(x)):.{dec}f}".replace(".", "").lstrip("0")
    return s or "0"


def kraken_checksum(book: Book, price_dec: int, qty_dec: int) -> int:
    """Kraken v2: top-10 asks (ascending) then top-10 bids (descending); '.' removed, leading zeros stripped, crc32."""
    b, a = book.sorted()
    s = "".join(_kfmt(v[0], price_dec) + _kfmt(v[1], qty_dec) for _, v in a[:10])
    s += "".join(_kfmt(v[0], price_dec) + _kfmt(v[1], qty_dec) for _, v in b[:10])
    return zlib.crc32(s.encode())
