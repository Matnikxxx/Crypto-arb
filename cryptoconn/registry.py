"""Exchange registry: every exchange the installed CCXT knows, with declared (not verified!) capabilities."""
from __future__ import annotations

import ccxt

NATIVE_WS = {"binance", "binanceus", "bybit", "okx", "kraken", "coinbase"}
CAPS = ("fetchTime", "fetchMarkets", "fetchTicker", "fetchTickers", "fetchBidsAsks", "fetchOrderBook", "fetchTrades", "fetchOHLCV")


def discover() -> list[dict]:
    out = []
    for i in sorted(ccxt.exchanges):
        try:
            ex = getattr(ccxt, i)()
        except Exception as e:                            # a broken constructor must not hide the others
            out.append({"id": i, "error": f"{type(e).__name__}"})
            continue
        out.append({"id": i, "name": ex.name, "countries": ex.countries if isinstance(ex.countries, list) else [ex.countries],
                    "rate_limit_ms": ex.rateLimit, "timeframes": sorted((ex.timeframes or {}).keys()),
                    "declared": {c: ex.has.get(c) for c in CAPS}, "native_ws_adapter": i in NATIVE_WS})
    return out
