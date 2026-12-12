# Cross-exchange arbitrage (`xarb/`)

The methodology is `strategies/CROSS_EXCHANGE_ARBITRAGE_STRATEGY.md`. Its crypto mapping is `strategies/CRYPTO_ADAPTATION.md`.

## Instrument equivalence

Two markets are treated as the same instrument only when all of these hold:
- Same canonical base (XBT is mapped to BTC).
- Same quote. USD, USDT and USDC are never merged.
- Both are spot.
- Both are active.

Symbols that merely look alike are not grouped (`marketdata.universe.cross_exchange_groups`). Gemini markets whose status is unknown are excluded.

## Execution model

1. **Pre-funded (default, `xarb.mode = "prefunded"`).**
   - Quote and base inventory sit on every exchange in advance (`prefunded_portfolio`).
   - A trade buys on A and sells on B at the same time. Nothing moves between exchanges.
   - Inventory drifts. When the quote on A or the base on B runs out, opportunities are rejected with `inventory_exhausted`.
   - Setup is treated as an existing deposit; no setup trades are simulated.
2. **Transfer (`xarb.mode = "transfer"`).** Buy on A, withdraw, deposit, sell on B. Transfers are never instant. The cost is a withdrawal fee plus `risk_z × vol × sqrt(delay)` price risk over `transfer.default_delay_min`. Withdrawal and deposit availability cannot be verified with public endpoints, so the best such opportunity is classified **B (transfer_path_unverified)** and is never executed.

## Opportunity evaluation (`xarb/opportunity.py::evaluate`)

For each ordered exchange pair (buy A, sell B), using only books that pass `book_problems`:

```
gross      = sell VWAP x qty - buy VWAP x qty      (both sides walked through the book; no top-of-book shortcut)
fees       = taker fee A on buy notional + taker fee B on sell notional
buffer     = slippage_buffer_bps x (buy + sell notional)
latency    = buy notional x latency_vol_bps_per_sqrt_s x sqrt(max latency s)
transfer   = 0 in pre-funded mode; withdrawal fee + price risk in transfer mode
net        = gross - fees - buffer - latency - transfer
```

- The size search tries every cumulative book level up to `max_notional_quote` and the available inventory.
- Each size is rounded down to both exchanges' amount precision.
- The size with the best net profit is kept.
- Taker fee source: a config override, else the fee CCXT reports for the market, else `fees.default_taker_bps`. The source is stored with every opportunity.

Classes:

| Class | Meaning |
|---|---|
| A | Executable: net > 0, net bps ≥ `min_net_edge_bps`, minimum order size met, books fresh |
| B | Positive net, but needs an unverified transfer path. Not executed. |
| D | Invalid. The reason is recorded: `buy_book_stale`, `no_gross_spread`, `negative_net_after_costs`, `below_min_net_edge`, `below_min_order_<ex>`, `inventory_exhausted`, `insufficient_depth_or_precision` |

`inventory_capped` is an informational flag. It means the size was limited by inventory rather than by `max_notional_quote`.

## Strategy (`xarb/strategy.py::XArbStrategy`)

- One active trade per instrument group.
- On each event, it evaluates all ordered exchange pairs and sends the best class-A opportunity as two orders with the same `trade_id`. The risk manager approves or rejects them together.
- Legs fill independently, with per-exchange latency. A leg can fail if the book moves or the wait exceeds `max_book_wait_ms`.
- If the legs do not net to zero, the residual is unwound on the best valid venue and counted as a `leg_mismatch`.
- Reports include `arb_net_pnl` (closed-trade PnL after fees) and `inventory_mtm_pnl` (inventory revaluation, not arbitrage profit). The two are kept separate.

## Research

See `docs/STRATEGY_RESEARCH.md`. Executable research needs recorded order books. Candle-based "indicative" divergence is labelled **INDICATIVE ONLY** and is never used for a profitability claim.

## Limits of the model

- Recorded snapshots are taken every few seconds. Real books change in between, and fills are only as good as the snapshot cadence.
- Queue position, hidden liquidity and self-impact on later snapshots are not modelled.
- Exchange-specific withdrawal limits, network fees and confirmation times are not available from public endpoints.
