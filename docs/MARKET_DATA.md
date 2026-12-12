# Market data

## Sources

All data comes from public endpoints through `cryptoconn/`. Nothing is synthesised outside the test suite (`tests/helpers.py`). Missing data stays missing: gaps are reported and never filled.

## Storage: `data/market.sqlite` (`marketdata/store.py`)

| Table | Key | Content |
|---|---|---|
| `candles` | (exchange, symbol, timeframe, ts) | OHLCV, `ts` = bar open in ms UTC. Inserts use `INSERT OR IGNORE`, so re-collection never duplicates rows. |
| `markets` | (exchange, symbol) | base, quote, type, active, precision and precision mode, min amount and cost, maker and taker fee (as reported by CCXT), update time |
| `book_snapshots` | (exchange, symbol, ts_local) | Order-book snapshots (JSON levels), exchange timestamp, source (`ws` or `rest`) |
| `collection_log` | - | One row per series per run: requests, fetched, inserted, rejected, range, status |

Parquet export: `python -m marketdata.collect ... --parquet` writes `data/parquet/<exchange>/<timeframe>/<symbol>.parquet`.

In GitHub Actions, the database persists between runs through `actions/cache`: a new key per run, restored by prefix. The cache is evicted after 7 days without use. If that happens, run the collection workflow again; collection is incremental and idempotent.

## Collection (`marketdata/collect.py`)

```
python -m marketdata.collect --exchanges okx,kraken --assets BTC,ETH --timeframes 1h,4h,1d --days 365 --max-requests 3000 [--parquet]
```

- **Symbol resolution.** Each exchange uses one quote currency per portfolio: `universe.quote_by_exchange`, else the first of `quote_preference` available for all assets (`resolve_single_quote`). USD, USDT and USDC are never merged.
- **Incremental.** Each series resumes from its last stored bar.
- **Request budget.** `max_requests` stops the run cleanly. The next run continues from where it stopped.
- **Validation before insert** (`quality.validate_rows`). Rows are rejected if they contain NaN, non-positive prices, inconsistent OHLC (high below open, close or low, and so on), negative volume, a timestamp not aligned to the timeframe, a bar that is still open or in the future, or a duplicate. Rejections are counted, not repaired.
- **Coverage report.** `results/history/coverage.json` and the dashboard Overview list per-series bars, range, gaps and outliers (`quality.check_series`).

### Exchange-side history limits (observed 2026-12-12)

- **Kraken** public OHLCV returns only the latest 720 bars per timeframe: 30 days of 1h and 120 days of 4h. Its 1d history is complete. Repeated collection runs extend the stored history forward over time.
- **Coinbase** has no 4h timeframe. It is listed under `unsupported_timeframes` in the coverage report and is never resampled.

The first full run stored **809,916 candles**:
- 7 exchanges × 12 assets × 1h, 4h and 1d over 365 days, with 240 series in total, all `ok`.
- 2,364 requests over 517 s.
- 216 still-open bars were rejected. No other rows were rejected.

## Order-book capture (`marketdata/capture.py`)

Candles cannot show executable cross-exchange prices. Executable xarb research needs recorded books:

```
python -m marketdata.capture --minutes 20 --every 15 --exchanges okx,kraken,coinbase --assets BTC,ETH
```

- `plan()` builds the equivalence groups: the same base and quote, spot, active on at least 2 exchanges (`cross_exchange_groups`). Symbols that merely look alike are not grouped. A group needs identical canonical base and quote, and the market must be spot and active.
- Snapshots that fail `book_problems` (empty side, crossed, unsorted, non-positive level, stale) are not stored.

## Live data (`marketdata/live.py`)

`LiveMarketData` serves the paper trader:
- Native WS for binanceus, okx, kraken and coinbase.
- Bounded REST polling elsewhere.
- `book()` returns a book only when it is valid and fresh, and counts every rejection by reason (`health()`).

## Cross-exchange quality

`quality.cross_exchange_deviation` flags bars whose close deviates from the cross-exchange median by more than a threshold. This catches bad prints and mismatched instruments.
