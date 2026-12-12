# Risk management (`risk/manager.py`)

One `RiskManager` per strategy slot. Backtests and paper trading use the same class and the same limits (`configs/platform.json` → `risk`).

## Pre-trade checks (`check_group`)

All legs of one decision (the same `trade_id`) are approved or rejected **together**, so a lone leg is never opened. Exposure limits use the combined effect of the legs: a buy on A and a sell on B of the same asset add no net asset exposure.

| Limit | Key | Rejection |
|---|---|---|
| Trading halted | - | `halted (<reason>)` |
| Equity ≤ 0 | - | `non_positive_equity` |
| Open positions | `max_open_positions` | `max_open_positions` |
| Position size per leg | `max_position_pct` × equity | `max_position_size` |
| Data age | `max_data_age_ms` | `stale_data` |
| Net edge | `min_net_profit_bps` | `below_min_net_profit` |
| Expected slippage | `max_slippage_bps` | `max_slippage` |
| Book liquidity | `min_liquidity_quote` | `min_liquidity` |
| Quote balance (× 1.002 buffer) | - | `insufficient_<quote>_on_<exchange>` |
| Base balance (unless shorts are modelled) | - | `insufficient_<base>_on_<exchange>` |
| Net asset exposure | `max_asset_exposure_pct` | `max_asset_exposure` |
| Exposure per exchange | `max_exchange_exposure_pct` | `max_exchange_exposure` |
| Gross capital used | `max_capital_allocation` | `max_capital_allocation` |

Rejections are counted by reason. The counts are reported in backtests, paper state and the dashboard.

## Exits are never blocked

Orders with `opening=False` bypass the entry checks. This covers exits, residual-leg unwinds and repairs. A halted or limit-breaching strategy can always flatten.

## Halts

- **Automatic** halts:
  - Drawdown from peak equity ≥ `max_drawdown_pct`.
  - Loss since the start of the UTC day ≥ `max_daily_loss_pct`.
- **Manual** halts:
  - `RiskManager.halt()`.
  - `paper.halt=true` in config.
  - The STOP file. See `docs/PAPER_TRADING.md`.
- `reset()` clears a halt. It is never called automatically.
- Every halt is logged with its timestamp in `events`.

## Strategy-level risk (not in the risk manager)

- **xarb.**
  - Order books are validated before evaluation.
  - Only one active trade per instrument.
  - A residual leg is unwound on the next valid book.
- **statarb.**
  - Stop-loss z and maximum holding period.
  - Leg repair (`max_repair_attempts`), then a flatten.
  - No entries during warm-up.
