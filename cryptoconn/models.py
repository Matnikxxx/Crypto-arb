"""Common internal structures. `raw` always keeps the exchange-specific payload."""
from __future__ import annotations

import dataclasses as dc
import time


def now_ms() -> int:
    return int(time.time() * 1000)


@dc.dataclass
class Market:
    exchange: str
    symbol: str                    # ccxt unified, e.g. BTC/USDT
    id: str                        # exchange-native id, e.g. BTCUSDT
    base: str
    quote: str
    type: str                      # spot | swap | future | option | margin-only etc. (ccxt)
    spot: bool
    active: bool | None            # None = exchange does not say (NOT assumed True)
    contract: bool = False
    linear: bool | None = None
    inverse: bool | None = None
    settle: str | None = None
    contract_size: float | None = None
    expiry: int | None = None
    price_precision: float | None = None
    amount_precision: float | None = None
    precision_mode: int | None = None   # ccxt TICK_SIZE=4 / DECIMAL_PLACES=2 / SIGNIFICANT_DIGITS=3
    min_amount: float | None = None
    min_cost: float | None = None
    min_price: float | None = None
    maker: float | None = None
    taker: float | None = None
    raw: dict = dc.field(default_factory=dict, repr=False)


@dc.dataclass
class Ticker:
    exchange: str
    symbol: str
    bid: float | None
    ask: float | None
    bid_size: float | None
    ask_size: float | None
    last: float | None
    base_volume: float | None
    quote_volume: float | None
    exchange_ts_ms: int | None     # None when the exchange gives no timestamp (not invented)
    local_ts_ms: int
    raw: dict = dc.field(default_factory=dict, repr=False)

    @property
    def spread_bps(self):
        if self.bid and self.ask and self.bid > 0:
            return (self.ask - self.bid) / self.bid * 1e4


@dc.dataclass
class OrderBook:
    exchange: str
    symbol: str
    bids: list                     # [(price, size)] best (highest) first
    asks: list                     # [(price, size)] best (lowest) first
    exchange_ts_ms: int | None
    local_ts_ms: int
    nonce: int | None = None       # exchange sequence / update id when provided
    source: str = "rest"           # rest | ws
    raw: dict = dc.field(default_factory=dict, repr=False)

    @property
    def best_bid(self):
        return self.bids[0] if self.bids else None

    @property
    def best_ask(self):
        return self.asks[0] if self.asks else None

    @property
    def crossed(self) -> bool:
        return bool(self.bids and self.asks and self.bids[0][0] >= self.asks[0][0])

    def age_ms(self, now: int | None = None) -> int:
        return (now or now_ms()) - (self.exchange_ts_ms or self.local_ts_ms)

    def is_stale(self, max_age_ms: int, now: int | None = None) -> bool:
        """Staleness uses local receipt time (exchange clocks may be skewed or absent)."""
        return (now or now_ms()) - self.local_ts_ms > max_age_ms

    def depth(self, levels: int | None = None) -> dict:
        def cum(side):
            tot, out = 0.0, []
            for p, s in side[:levels]:
                tot += s
                out.append((p, s, tot))
            return out
        return {"bids": cum(self.bids), "asks": cum(self.asks)}


@dc.dataclass
class Trade:
    exchange: str
    symbol: str
    id: str | None
    side: str | None
    price: float
    amount: float
    exchange_ts_ms: int | None
    raw: dict = dc.field(default_factory=dict, repr=False)


@dc.dataclass
class Candle:
    exchange: str
    symbol: str
    timeframe: str
    ts_ms: int                     # candle open time, UTC ms
    open: float
    high: float
    low: float
    close: float
    volume: float
