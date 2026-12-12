# Backtesting (`backtest/`)

```
python -m backtest.run --strategy statarb --exchange okx --pair ETH/USDT,BTC/USDT --timeframe 1h \
    [--start 2026-01-01 --end 2026-10-01 --capital 100 --fee-mult 1 --slippage-bps 5 --latency-ms 500 \
     --params '{"z_entry":2,"lookback":120}' --set statarb.allow_short=false --label my-test]
python -m backtest.run --strategy xarb --assets BTC,ETH [--params '{"min_net_edge_bps":5,"max_notional_quote":50}']
```

Results go to `results/backtests/<id>.json`. Each holds the config fingerprint, the parameters, the assumptions, the metrics, the equity curve (downsampled), the trades, the fills, the risk summary and a Monte Carlo analysis.

## Engine

The engine is event-driven and processes events in strict timestamp order. See `docs/ARCHITECTURE.md` for the order within a batch.

No look-ahead:
- A candle opening at `t` is visible to the strategy only at `t + timeframe`.
- Orders fill only against data at or after `submit + latency`.
- Spread statistics are incremental.
- Tests verify that appending future data does not change past decisions, and that fills never use the decision bar.

## Execution models

| Model | Used by | Fill rule |
|---|---|---|
| Candle (approximate) | statarb | Next bar open, worsened by `backtest.candle_slippage_bps`. Quantity capped at `execution.max_participation` × the bar volume; the rest stays unfilled. Candles show nothing about intrabar spread or depth, and every report labels this model approximate. |
| Book | xarb | First recorded snapshot of that exchange and symbol at or after `submit + latency` (per-exchange latency). Walks the displayed depth, so partial fills are possible. If no snapshot arrives within `execution.max_book_wait_ms`, the order fails. |

Every fill pays the taker fee for its exchange (override, else CCXT market fee, else the default), times `fee_multiplier`.

## Costs recorded

Per trade and in total:
- gross PnL
- fees
- slippage versus the reference price
- short financing
- net PnL

Gross is never reported as profit.

## Metrics (`backtest/metrics.py`)

**Return and risk:**
- ROI and net PnL.
- Max drawdown and its duration.
- Daily Sharpe and Sortino. These are `None` when the period is under 2 days.
- Annualised return, only for periods of 30 days or more.
- Exposure: share of time in market, average gross exposure.

**Trades:**
- Trade count, win rate, average win and loss, profit factor, expectancy.
- Average holding time and exit-reason counts.
- Failed orders and leg mismatches.

**Robustness:**
- Monte Carlo (`backtest.monte_carlo_runs`): trade-order bootstrap giving drawdown and final-PnL percentiles.
- Regimes: trend and volatility classified from past data only, with PnL per regime.

**Capital examples:**
- 100, 1,000 and 10,000, scaled **linearly** from the run.
- Labelled as not accounting for depth, minimum orders or impact.

## Running from the dashboard

The Backtesting page builds a ready-to-paste `gh workflow run backtest.yml -f ...` command. A static site cannot start a workflow.
