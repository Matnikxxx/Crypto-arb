# Crypto exchange connectivity (2026-12-12T21:02:20Z)

Public endpoints only, no API keys. WS window 20.0s, total runtime 45.7s. Disabled in config: whitebit, bingx, poloniex, lbank

| exchange | status | spot pairs | ticker | order book | ohlcv | trades | WS | notes |
|---|---|---|---|---|---|---|---|---|
| binance | **restricted** | None | - | - | - | - | skipped | health: restricted; markets: restricted |
| binanceus | **connected** | 267 | ok 519ms | ok 304ms | ok 181ms | ok 355ms | connected |  |
| bybit | **restricted** | None | - | - | - | - | skipped | health: restricted; markets: restricted |
| okx | **connected** | 1253 | ok 258ms | ok 297ms | ok 197ms | ok 406ms | connected |  |
| kraken | **connected** | 1336 | ok 504ms | ok 1203ms | ok 1114ms | ok 2452ms | connected |  |
| coinbase | **connected** | 895 | ok 31ms | ok 104ms | ok 103ms | ok 291ms | connected |  |
| kucoin | **connected** | 965 | ok 189ms | ok 184ms | ok 177ms | ok 385ms | not_tested |  |
| gate | **connected** | 2119 | ok 161ms | ok 161ms | ok 534ms | ok 425ms | not_tested |  |
| bitget | **connected** | 3645 | ok 204ms | ok 202ms | ok 183ms | ok 405ms | not_tested |  |
| bitstamp | **connected** | 254 | ok 8ms | ok 121ms | ok 160ms | ok 179ms | not_tested |  |
| mexc | **connected** | 1535 | ok 622ms | ok 307ms | ok 171ms | ok 365ms | not_tested |  |
| htx | **connected** | 632 | ok 176ms | ok 173ms | ok 183ms | ok 356ms | not_tested |  |
| cryptocom | **connected** | 528 | ok 194ms | ok 279ms | ok 224ms | ok 407ms | not_tested |  |
| gemini | **connected** | 0 (+333 status unknown) | ok 381ms | ok 499ms | ok 518ms | ok 999ms | not_tested |  |
| bitfinex | **connected** | 196 | ok 687ms | ok 1080ms | ok 922ms | ok 1242ms | not_tested |  |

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
- **binanceus** connected: messages=171, book_updates=126, snapshots=2, first_book_s=3.471038341522217, latency_median_ms=80.0, ws_vs_rest_mid_ok=True
- **bybit** skipped: detail=REST status restricted
- **okx** connected: messages=299, book_updates=296, first_book_s=2.0481255054473877, latency_median_ms=89.0, ws_vs_rest_mid_ok=True
- **kraken** connected: messages=1945, book_updates=1922, checksum_ok=1922, first_book_s=0.7326877117156982, latency_median_ms=49.0, ws_vs_rest_mid_ok=True
- **coinbase** connected: messages=557, book_updates=535, first_book_s=0.2493603229522705, latency_median_ms=25.0, ws_vs_rest_mid_ok=True