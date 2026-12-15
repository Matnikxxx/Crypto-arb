# Consensus Momentum v6 forward test

Spec: `strategies/CONSENSUS_MOMENTUM_V6_STRATEGY.md`. Code: `momentum/`. Workflow: "7. Consensus Momentum forward test".
Paper only: public OKX USDT-perpetual 4h candles and funding; fills simulated at the candle close; no keys, no orders.

## Daily check

Run the workflow with `mode=forward` (empty `through` = yesterday, UTC). It replays every completed 4h candle not yet
processed, applies the spec's rules, and updates the ledger in `results/forward/cm6/state.json` on the
`platform-results` branch. Re-running a date changes nothing.

- Starting balance 1000, split equally: 250 per coin (BTC, ETH, SOL, XRP).
- Costs: 0.05% taker fee per side, 2 bps slippage per side, real OKX funding while a position is open.
- Lot size and minimum order from OKX market data.

## Port verification (2026-12-15)

Compared with the strategy's public trader.dev backtest on BYBIT:BTCUSDT.P 4h (result 01M4MCQXEAN4PHVR5S6G81V3R9),
2026-01-01 to 2026-12-12, at the position level:

- 19 of trader.dev's 24 positions have the same entry and exit candle in this port; the other 5 differ by 1-2
  candles (OKX vs Bybit prices near the 0.50 entry threshold); the port has 3 extra short positions.
- Win rate by position: trader.dev 54%, port 52%.
- trader.dev's engine closes part of most shorts one candle after entry, so its 24 positions appear as 43 trades and
  its reported win rate (33%) is lower. The Pine rules only close whole positions, so the port does not copy this.
- Times: trader.dev reports bar open times; the port reports the candle close time (when the order fills).
