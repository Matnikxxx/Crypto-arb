# Crypto-arb: crypto arbitrage research, backtesting and paper trading

Cryptocurrency-only research platform. **Paper trading only.**

What the code never does:
- It never places real orders.
- It calls no private or account endpoints.
- It never withdraws, deposits or transfers funds.
- It needs no exchange credentials or API keys.
- It has no switch into live trading.

These limits are enforced in the architecture (see `docs/ARCHITECTURE.md`, "Safety boundary") and checked by a test. They are not just a UI setting.

Two strategy families are kept strictly separate:

| Family | Methodology (authoritative) | Crypto adaptation | Code |
|---|---|---|---|
| Cross-exchange arbitrage | `strategies/CROSS_EXCHANGE_ARBITRAGE_STRATEGY.md` | `strategies/CRYPTO_ADAPTATION.md` | `xarb/` |
| Statistical arbitrage / pairs | `strategies/STATISTICAL_ARBITRAGE_STRATEGY.md` | `strategies/CRYPTO_ADAPTATION.md` | `statarb/` |

## Layout

| Path | Purpose |
|---|---|
| `cryptoconn/` | Public exchange connectivity: CCXT REST plus native public WebSockets. Read-only. |
| `marketdata/` | SQLite candle and order-book store, collector, quality checks, symbol and fee resolution, live feed, book capture. |
| `xarb/` | Order-book walking, opportunity evaluation net of all costs, cross-exchange strategy. |
| `statarb/` | Statistical tests, pair discovery, causal spread model, pairs strategy. |
| `backtest/` | Event-driven engine, simulated broker (candle and book models), portfolio, metrics, run CLI. |
| `risk/` | Shared risk manager, used by backtests and paper trading. |
| `research/` | Grid or random search, walk-forward, out-of-sample test, sensitivity, gates. |
| `paper/` | Bounded paper-trading runner on live public data, with persistent paper accounts. |
| `reporting/` | Result storage, job status, report and static-site builder. |
| `dashboard/` | Static responsive dashboard (vanilla HTML/CSS/JS, no build step). |
| `core/` | Config loading and validation, utilities. |
| `configs/` | `platform.json` (all settings), `schema.json` (validation rules), `crypto_exchanges.json` (connectivity). |
| `.github/workflows/` | Manual workflows. None runs on a schedule. |
| `docs/` | Detailed documentation, listed below. |

## Quick start (local)

```bash
pip install -r requirements.txt
python -m core.config validate
python -m pytest -q tests                      # needs no network
python -m cryptoconn.connectivity --ws-seconds 10
python -m marketdata.collect --exchanges okx,kraken --assets BTC,ETH --timeframes 1h --days 90
python -m research.run --family statarb --exchange okx --timeframe 1h
python -m backtest.run --strategy statarb --exchange okx --pair ETH/USDT,BTC/USDT --timeframe 1h
python -m marketdata.capture --minutes 10      # records order books for the xarb backtest and research
python -m backtest.run --strategy xarb --assets BTC,ETH
python -m paper.engine --strategies xarb --minutes 15
python -m reporting.build --results results --out site && python -m http.server -d site
```

## Quick start (GitHub Actions)

Run the workflows from the Actions tab in this order:
1. Exchange connectivity
2. Historical data collection
3. Strategy research
4. Backtest
5. Paper trading
6. Reports and dashboard

Every workflow is manual (`workflow_dispatch`) and time-bounded. Results go to the `platform-results` branch and to run artifacts. See `docs/GITHUB_ACTIONS.md`.

## Documentation

- `docs/ARCHITECTURE.md`
- `docs/EXCHANGE_CONNECTIVITY.md`
- `docs/MARKET_DATA.md`
- `docs/CROSS_EXCHANGE_ARBITRAGE.md`
- `docs/STATISTICAL_ARBITRAGE.md`
- `docs/STRATEGY_RESEARCH.md`
- `docs/BACKTESTING.md`
- `docs/PAPER_TRADING.md`
- `docs/RISK_MANAGEMENT.md`
- `docs/DASHBOARD.md`
- `docs/GITHUB_ACTIONS.md`
- `docs/CONFIGURATION.md`

## Honesty rules the code follows

- Net profit is always computed after taker fees on both legs, book-walk slippage, a latency-risk buffer and, where relevant, transfer costs. Gross spread is reported separately and is never counted as profit.
- Transfers are never instant. The default model is pre-funded inventory. Transfer paths are marked UNVERIFIED and carry delay, fee and price-risk costs.
- Correlation is only a pre-filter. Pairs must pass Engle-Granger with an FDR correction and the stability checks.
- Backtests are causal: decisions see only data available at decision time, and tests check this.
- No data is synthesised outside the test suite. Missing data stays missing.
- A strategy is "PASS" only if every research gate passes on an untouched test window. Most strategies fail, and that is the expected result.

## Removed

The previous stock-market engine was removed. That covers the Twelve Data provider, the stock statarb and xarb pipelines, and their configs and workflows. The `TWELVE_DATA_API_KEY` repository secret is no longer used by anything and can be deleted in Settings.
