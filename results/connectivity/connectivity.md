# Crypto exchange connectivity (2026-12-12T21:37:34Z)

Public endpoints only, no API keys. WS window 15.0s, total runtime 37.7s. Disabled in config: whitebit, bingx, poloniex, lbank

| exchange | status | spot pairs | ticker | order book | ohlcv | trades | WS | notes |
|---|---|---|---|---|---|---|---|---|
| binance | **restricted** | None | - | - | - | - | skipped | health: restricted; markets: restricted |
| binanceus | **connected** | 267 | ok 228ms | ok 178ms | ok 178ms | ok 384ms | connected |  |
| bybit | **restricted** | None | - | - | - | - | skipped | health: restricted; markets: restricted |
| okx | **connected** | 1253 | ok 188ms | ok 240ms | ok 191ms | ok 402ms | connected |  |
| kraken | **connected** | 1336 | ok 914ms | ok 1309ms | ok 1201ms | ok 2401ms | connected |  |
| coinbase | **connected** | 895 | ok 57ms | ok 52ms | ok 219ms | ok 119ms | connected |  |
| kucoin | **connected** | 965 | ok 175ms | ok 180ms | ok 181ms | ok 427ms | not_tested |  |
| gate | **connected** | 2119 | ok 183ms | ok 158ms | ok 191ms | ok 323ms | not_tested |  |
| bitget | **connected** | 3645 | ok 175ms | ok 387ms | ok 177ms | ok 444ms | not_tested |  |
| bitstamp | **connected** | 254 | ok 215ms | ok 214ms | ok 166ms | ok 210ms | not_tested |  |
| mexc | **connected** | 1535 | ok 911ms | ok 299ms | ok 173ms | ok 345ms | not_tested |  |
| htx | **connected** | 632 | ok 181ms | ok 187ms | ok 181ms | ok 369ms | not_tested |  |
| cryptocom | **connected** | 528 | ok 187ms | ok 191ms | ok 197ms | ok 415ms | not_tested |  |
| gemini | **connected** | 0 (+333 status unknown) | ok 320ms | ok 500ms | ok 522ms | ok 1000ms | not_tested |  |
| bitfinex | **connected** | 196 | ok 665ms | ok 660ms | ok 809ms | ok 1239ms | not_tested |  |

## Failed / unsupported steps (full detail)

- **binance** `health` [restricted]: restricted: ExchangeNotAvailable on fetchTime: binance GET https://api.binance.com/api/v3/time 451  {
  "code": 0,
  "msg": "Service unavailable from a restricted location according to 'b. Eligibility' in https://www.binance.com/en/terms. Please c
- **binance** `markets` [restricted]: restricted: ExchangeNotAvailable on load_markets: binance GET https://api.binance.com/api/v3/exchangeInfo 451  {
  "code": 0,
  "msg": "Service unavailable from a restricted location according to 'b. Eligibility' in https://www.binance.com/en/terms. 
- **bybit** `health` [restricted]: restricted: RateLimitExceeded on fetchTime: bybit GET https://api.bybit.com/v5/market/time 403 Forbidden {
    error:The Amazon CloudFront distribution is configured to block access from your country
}
- **bybit** `markets` [restricted]: restricted: RateLimitExceeded on load_markets: bybit GET https://api.bybit.com/v5/market/instruments-info?category=spot 403 Forbidden {
    error:The Amazon CloudFront distribution is configured to block access from your country
}

## WebSocket details

- **binance** skipped: detail=REST status restricted
- **binanceus** connected: messages=219, book_updates=109, snapshots=2, first_book_s=2.8766543865203857, latency_median_ms=77, ws_vs_rest_mid_ok=True
- **bybit** skipped: detail=REST status restricted
- **okx** connected: messages=222, book_updates=219, first_book_s=2.024866819381714, latency_median_ms=92, ws_vs_rest_mid_ok=True
- **kraken** connected: messages=841, book_updates=824, checksum_ok=824, first_book_s=0.5282399654388428, latency_median_ms=49.0, ws_vs_rest_mid_ok=True
- **coinbase** connected: messages=413, book_updates=396, first_book_s=0.14290571212768555, latency_median_ms=25.0, ws_vs_rest_mid_ok=True