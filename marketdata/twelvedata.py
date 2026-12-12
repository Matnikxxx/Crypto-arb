"""Twelve Data REST client. Auth via `Authorization: apikey <key>` header (never a query param).
The key is read from TWELVE_DATA_API_KEY, never logged, never stored, and redacted from every message.
Credits (Basic plan): 1 per symbol per request; 8/min, 800/day."""
from __future__ import annotations

import logging
import os
import random
import time

import pandas as pd
import requests

from . import errors as E
from .base import Candles, MarketDataProvider
from .quota import CreditLedger

log = logging.getLogger("marketdata.twelvedata")
BASE = "https://api.twelvedata.com"
ENV = "TWELVE_DATA_API_KEY"
INTRADAY = {"1min", "5min", "15min", "30min", "45min", "1h", "2h", "4h"}
INTERVAL_MIN = {"1min": 1, "5min": 5, "15min": 15, "30min": 30, "45min": 45, "1h": 60, "2h": 120, "4h": 240}


class TwelveDataClient(MarketDataProvider):
    name = "twelvedata"

    def __init__(self, api_key=None, *, session=None, ledger=None, timeout=(5, 30), max_retries=4,
                 backoff=2.0, sleep=time.sleep, base_url=BASE):
        key = api_key or os.environ.get(ENV)
        if not key:
            raise E.MissingKeyError(f"{ENV} is not set")
        self.__key = key
        self.s = session or requests.Session()
        self.ledger = ledger or CreditLedger()
        self.timeout, self.max_retries, self.backoff, self.sleep, self.base = timeout, max_retries, backoff, sleep, base_url
        self._warned_headers = False

    def __repr__(self):
        return "TwelveDataClient(key=***)"

    def _redact(self, text) -> str:
        return str(text).replace(self.__key, "***")

    # ---- transport -------------------------------------------------------------------------
    def _request(self, path, params=None, cost=1):
        params = {k: v for k, v in (params or {}).items() if v is not None}
        headers = {"Authorization": f"apikey {self.__key}"}
        last = None
        for attempt in range(self.max_retries + 1):
            self.ledger.acquire(cost)
            try:
                r = self.s.get(f"{self.base}/{path}", params=params, headers=headers, timeout=self.timeout)
            except (requests.Timeout, requests.ConnectionError) as ex:
                last = E.NetworkError(f"{type(ex).__name__} on /{path}")
                log.warning("network error on /%s (attempt %d)", path, attempt + 1)
                self.sleep(self.backoff * 2 ** attempt + random.random() * 0.2)
                continue
            self.ledger.record(cost)
            try:
                body = r.json()
            except ValueError:
                body = None
            err = isinstance(body, dict) and body.get("status") == "error"
            code = int(body.get("code", r.status_code)) if err else r.status_code
            msg = self._redact(body.get("message", "")) if err else ""
            if code == 429:
                if "day" in msg.lower() or "daily" in msg.lower():
                    self.ledger.exhaust_day()
                    raise E.DailyQuotaExceeded(msg or "daily credit limit reached")
                self.ledger.block_minute()
                ra = r.headers.get("Retry-After") if hasattr(r, "headers") else None
                wait = max(float(ra) if ra and str(ra).replace(".", "").isdigit() else 0.0, self.backoff * 2 ** attempt)
                last = E.RateLimitError(msg or "rate limited")
                log.warning("429 on /%s; backing off %.1fs", path, wait)
                self.sleep(wait)
                continue
            if code >= 500:
                last = E.NetworkError(f"HTTP {code} on /{path}")
                self.sleep(self.backoff * 2 ** attempt + random.random() * 0.2)
                continue
            if code == 401:
                raise E.AuthError(msg or "invalid API key")
            if code == 403:
                raise E.PlanRestricted(msg or "not available on this plan")
            if code == 404:
                raise E.SymbolNotFound(msg or "data not found")
            if code == 400 or (err and code >= 400):
                low = msg.lower()
                if "symbol" in low and ("not found" in low or "invalid" in low or "missing" in low):
                    raise E.SymbolNotFound(msg)
                raise E.BadRequest(msg or f"HTTP {code}")
            if r.status_code >= 400:
                raise E.BadRequest(f"HTTP {r.status_code}")
            return body
        raise last or E.NetworkError("request failed")

    # ---- parsing ---------------------------------------------------------------------------
    @staticmethod
    def _frame(values, interval, tz_req) -> pd.DataFrame:
        df = pd.DataFrame(values)
        if df.empty:
            return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])
        dt = pd.to_datetime(df.pop("datetime"))
        if interval in INTRADAY:
            dt = dt.dt.tz_localize("UTC") if tz_req == "UTC" else dt          # we always request UTC
        df.index = pd.DatetimeIndex(dt, name="datetime")
        df = df.apply(pd.to_numeric, errors="coerce")
        if "volume" not in df:
            df["volume"] = float("nan")                                       # forex etc.: never invent volume
        return df[["open", "high", "low", "close", "volume"]].sort_index()

    def _to_candles(self, symbol, interval, adjust, body, params, tz_req):
        meta = body.get("meta", {}) if isinstance(body, dict) else {}
        return Candles(symbol=meta.get("symbol", symbol), interval=interval, adjust=adjust,
                       df=self._frame(body.get("values", []), interval, tz_req), exchange=meta.get("exchange"),
                       mic_code=meta.get("mic_code"), currency=meta.get("currency"),
                       exchange_timezone=meta.get("exchange_timezone"),
                       tz_stored="UTC" if interval in INTRADAY else "exchange-local-date", params=params)

    # ---- public API ------------------------------------------------------------------------
    def candles(self, symbol, interval="1day", *, exchange=None, mic_code=None, start=None, end=None,
                outputsize=5000, adjust="all") -> Candles:
        params = dict(symbol=symbol, interval=interval, exchange=exchange, mic_code=mic_code, start_date=start,
                      end_date=end, outputsize=outputsize, adjust=adjust, order="ASC",
                      timezone="UTC" if interval in INTRADAY else None)
        body = self._request("time_series", params)
        if not isinstance(body, dict) or "values" not in body:
            raise E.SymbolNotFound(f"no values returned for {symbol}")
        return self._to_candles(symbol, interval, adjust, body, params, params["timezone"])

    def candles_batch(self, symbols, interval="1day", *, start=None, end=None, outputsize=5000, adjust="all") -> dict:
        """Comma-batched request (no exchange arg). Returns {symbol: Candles | ProviderError}; costs len(symbols) credits."""
        params = dict(symbol=",".join(symbols), interval=interval, start_date=start, end_date=end,
                      outputsize=outputsize, adjust=adjust, order="ASC", timezone="UTC" if interval in INTRADAY else None)
        body = self._request("time_series", params, cost=len(symbols))
        if len(symbols) == 1 and "values" in body:
            body = {symbols[0]: body}
        out = {}
        for s in symbols:
            b = body.get(s) or body.get(s.upper())
            if not isinstance(b, dict):
                out[s] = E.SymbolNotFound(f"{s} missing from batch response")
            elif b.get("status") == "error" or "values" not in b:
                c, m = b.get("code"), self._redact(b.get("message", ""))
                out[s] = {401: E.AuthError, 403: E.PlanRestricted, 404: E.SymbolNotFound}.get(c, E.BadRequest)(m)
            else:
                out[s] = self._to_candles(s, interval, adjust, b, {**params, "symbol": s}, params["timezone"])
        return out

    def intraday_history(self, symbol, interval, *, max_pages=3, exchange=None, mic_code=None, adjust="all", start=None) -> Candles:
        """Page backwards (5000 bars/page, 1 credit/page) until max_pages, start, or provider returns nothing."""
        pages, end, first = [], None, None
        for _ in range(max_pages):
            try:
                c = self.candles(symbol, interval, exchange=exchange, mic_code=mic_code, end=end, start=start, adjust=adjust)
            except (E.SymbolNotFound, E.PlanRestricted):
                if first is None:
                    raise
                break
            if c.df.empty:
                break
            first = first or c
            pages.append(c.df)
            if len(c.df) < 5000:
                break
            end = (c.df.index.min() - pd.Timedelta(seconds=1)).strftime("%Y-%m-%d %H:%M:%S")
        df = pd.concat(pages).sort_index() if pages else pd.DataFrame()
        df = df[~df.index.duplicated(keep="last")]
        first.df = df
        return first

    def quote(self, symbol, *, exchange=None, mic_code=None) -> dict:
        return self._request("quote", dict(symbol=symbol, exchange=exchange, mic_code=mic_code))

    def price(self, symbol, *, exchange=None, mic_code=None) -> float:
        return float(self._request("price", dict(symbol=symbol, exchange=exchange, mic_code=mic_code))["price"])

    def list_symbols(self, *, exchange=None, mic_code=None, symbol=None, country=None) -> list[dict]:
        return self._request("stocks", dict(exchange=exchange, mic_code=mic_code, symbol=symbol, country=country)).get("data", [])

    def exchanges(self) -> list[dict]:
        return self._request("exchanges", {"type": "stock"}).get("data", [])

    def market_state(self, *, exchange=None, mic_code=None) -> list[dict]:
        b = self._request("market_state", dict(exchange=exchange, code=mic_code))
        return b if isinstance(b, list) else b.get("data", [b])

    def corporate_actions(self, symbol, *, exchange=None, mic_code=None) -> dict:
        """Splits/dividends. May require a paid plan: failures are returned per kind, not raised."""
        out = {}
        for kind in ("splits", "dividends"):
            try:
                out[kind] = self._request(kind, dict(symbol=symbol, exchange=exchange, mic_code=mic_code, range="5y"))
            except (E.PlanRestricted, E.SymbolNotFound, E.BadRequest) as ex:
                out[kind] = {"error": type(ex).__name__, "message": str(ex)}
        return out

    def api_usage(self) -> dict:
        u = self._request("api_usage", {}, cost=0)
        if isinstance(u, dict) and "daily_usage" in u:
            self.ledger.sync(u["daily_usage"])
        return u
