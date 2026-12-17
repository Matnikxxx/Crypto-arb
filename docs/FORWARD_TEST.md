# Strategy forward tests

Three separate paper ledgers, each starting at 1000 (250 per coin: BTC, ETH, SOL, XRP):

| Key | Spec | Code | Ledger | Started |
|---|---|---|---|---|
| cm6 | `strategies/CONSENSUS_MOMENTUM_V6_STRATEGY.md` | `momentum/cm6.py` | `results/forward/cm6/state.json` | 2026-12-14 |
| s76 | `strategies/S76_KELTNER_VOLUME_REGIME_STRATEGY.md` | `momentum/breakout.py` | `results/forward/s76/state.json` | 2026-12-16 |
| s77 | `strategies/S77_DONCHIAN_VR_REGIME_STRATEGY.md` | `momentum/breakout.py` | `results/forward/s77/state.json` | 2026-12-16 |

Workflow: "7. Strategy forward tests (CM6, S76, S77)", input `strategy` (default `all`).
Paper only: public OKX USDT-perpetual 4h candles and funding; fills simulated at the candle close; no keys, no orders.

## Daily check

Run the workflow with `mode=forward` (empty `through` = yesterday, UTC). It replays every completed 4h candle not yet
processed, applies the spec's rules, and updates each ledger above on the
`platform-results` branch. Re-running a date changes nothing.

- S76/S77 stops are stop orders checked from the next candle: filled at the stop, or at the open on a gap.
- Costs: 0.05% taker fee per side, 2 bps slippage per side, real OKX funding while a position is open.
- Lot size and minimum order from OKX market data.

## CM6 port verification (2026-12-15)

Compared with the strategy's public trader.dev backtest on BYBIT:BTCUSDT.P 4h (result 01M4MCQXEAN4PHVR5S6G81V3R9),
2026-01-01 to 2026-12-12, at the position level:

- 19 of trader.dev's 24 positions have the same entry and exit candle in this port; the other 5 differ by 1-2
  candles (OKX vs Bybit prices near the 0.50 entry threshold); the port has 3 extra short positions.
- Win rate by position: trader.dev 54%, port 52%.
- trader.dev's engine closes part of most shorts one candle after entry, so its 24 positions appear as 43 trades and
  its reported win rate (33%) is lower. The Pine rules only close whole positions, so the port does not copy this.
- Times: trader.dev reports bar open times; the port reports the candle close time (when the order fills).

## S76 / S77 port verification (2026-12-17)

`validate` on OKX, 2023-01-01 to 2026-12-16, Pine settings (0.05% fee, no slippage or funding, unrounded quantity,
10000 per coin, 3000 bars of warm-up history), matches every row of both specs' results tables:

| Coin | S76 return / trades / win / max DD | S77 return / trades / win / max DD |
|---|---|---|
| BTC | +119.5% / 64 / 41% / 8.6% | +102.6% / 61 / 39% / 8.1% |
| ETH | +49.4% / 64 / 38% / 11.7% | +85.0% / 44 / 50% / 7.0% |
| SOL | +48.4% / 73 / 36% / 8.7% | +51.9% / 79 / 34% / 10.4% |
| XRP | +33.1% / 73 / 29% / 15.0% | +28.0% / 95 / 33% / 16.9% |
