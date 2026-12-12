"""Provider interface. Add another free provider by implementing MarketDataProvider."""
from __future__ import annotations

import abc
import dataclasses as dc

import pandas as pd


@dc.dataclass
class Candles:
    symbol: str
    interval: str
    adjust: str
    df: pd.DataFrame                       # index 'datetime' ascending; cols open high low close [volume]
    exchange: str | None = None
    mic_code: str | None = None
    currency: str | None = None
    exchange_timezone: str | None = None   # exchange's own zone (info); stored index tz is documented in tz_stored
    tz_stored: str = "exchange-local-date"  # daily: calendar date; intraday: UTC
    params: dict = dc.field(default_factory=dict)   # request params, NEVER credentials


class MarketDataProvider(abc.ABC):
    name = "abstract"

    @abc.abstractmethod
    def candles(self, symbol, interval="1day", **kw) -> Candles: ...

    @abc.abstractmethod
    def quote(self, symbol, **kw) -> dict: ...

    @abc.abstractmethod
    def price(self, symbol, **kw) -> float: ...

    @abc.abstractmethod
    def list_symbols(self, **kw) -> list[dict]: ...
