# Crypto exchange connectivity (public data only)

Package `cryptoconn/`. Public REST (CCXT) and native public WebSockets. No API keys, no private endpoints, no orders, no trading, no paid dependencies (CCXT Pro is not used). No arbitrage logic lives here.

## Status is measured, not assumed
An exchange is `connected` only when a live test passes markets, ticker, order book and OHLCV. Other states: `partial`, `restricted` (geo-block), `failed`. Results come from the GitHub Actions run (the development sandbox cannot reach exchange hosts). Latest run: `connectivity/` on the `platform-results` branch, the workflow artifact, and the run summary. The table below was re-verified by the run of 2026-12-12 (13 connected, 2 restricted, 4 WS feeds connected).

| Exchange | REST | Spot pairs (active) | WS | Notes |
|---|---|---|---|---|
| binance | restricted | n/a | not reachable | HTTP 451 from GitHub runner IPs. Option for later: public mirrors `data-api.binance.vision`, `data-stream.binance.vision` (not implemented). |
| binanceus | connected | 267 | connected | depth diff + REST snapshot sync |
| bybit | restricted | n/a | not reachable | CloudFront geo-block from runner IPs |
| okx | connected | 1253 | connected | seqId validated. The `books` channel sends checksum 0, so the CRC check runs only when a nonzero checksum arrives |
| kraken | connected | 1336 | connected | CRC32 checksum verified live |
| coinbase | connected | 895 | connected | Advanced Trade public feed, gapless sequence validated |
| kucoin | connected | 965 | none (REST only) | |
| gate | connected | 2119 | none | ccxt id `gate` |
| bitget | connected | 3645 | none | |
| bitstamp | connected | 254 | none | |
| mexc | connected | 1535 | none | |
| htx | connected | 632 | none | order-book depth limit fallback |
| cryptocom | connected | 528 | none | bulk tickers limited to 1 symbol |
| gemini | connected | 0 active, 333 status unknown | none | exchange reports no market status; never assumed tradable |
| bitfinex | connected | 196 | none | order-book limit fallback |

Disabled by default (not yet tested): whitebit, bingx, poloniex, lbank.

## Public REST capabilities
Health/clock offset, markets (cached), spot identification, tickers, best bid/ask, order book snapshot and depth, recent trades, OHLCV, timeframes, precision and min-order limits. Everything normalises to `Market/Ticker/OrderBook/Trade/Candle` and keeps `raw`.

## WebSocket (native)
Binance/binanceus, Bybit, OKX, Kraken, Coinbase. Features: snapshot/delta sync, sequence validation, app-level ping, exponential backoff reconnect with jitter, stale detection (stale or crossed books are never returned), timestamp normalisation, health counters. A 403/451 handshake stops retries and reports `restricted`.

## Symbols
`cryptoconn/symbols.py`: assets canonicalised (XBT to BTC). Spot key is `(base, quote, spot)`. Derivatives keep settle, linear/inverse, contract size and expiry. USD, USDT and USDC are never merged. Status is preserved.

## Rate limits and reliability
One reused ccxt instance per exchange, `enableRateLimit`, pooled HTTP session, market caching, timeouts, retry with exponential backoff (longer for rate limits). Errors classified as `rate_limit | restricted | unsupported | bad_symbol | requires_auth | exchange_unavailable | network | exchange_error | unknown`. The test makes a few calls per exchange only; nothing polls.

## Run it
Actions, "1. Exchange connectivity" workflow, Run workflow. Inputs: `exchanges` (comma list, empty = all enabled), `exclude`, `ws_seconds` (default 20), `no_ws`. Runtime is bounded (15 min limit, about 1 minute typical).
Locally: `python -m cryptoconn.connectivity --only kraken,coinbase --ws-seconds 20`.

## Enable / disable exchanges
Edit `"enabled"` per exchange in `configs/crypto_exchanges.json`, or use `--only/--exclude`, or env `CRYPTO_EXCHANGES_ENABLED` / `CRYPTO_EXCHANGES_DISABLED`.

## Tests
`python -m pytest -q tests/test_cryptoconn.py` (mocked: init, discovery, normalisation, ticker/book/candles, rate limit, network failure, WS reconnect, stale book, unsupported capability).

## How the platform uses it
- `marketdata.collect` uses `RestClient` for OHLCV and market metadata.
- `marketdata.live.LiveMarketData` uses `WsFeed` for the exchanges with native WS (binanceus, okx, kraken, coinbase; binance and bybit too where reachable). The other exchanges use REST polling, never faster than `paper.poll_s` or the exchange rate limit. An exchange that reports `restricted` is no longer polled.
- Every book the platform uses passes `marketdata.quality.book_problems`, which rejects empty sides, crossed books, unsorted levels, non-positive levels and stale books (`risk.max_data_age_ms`). A rejected book is never treated as executable.
