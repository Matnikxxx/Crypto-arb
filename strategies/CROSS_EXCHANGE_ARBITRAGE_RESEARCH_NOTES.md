# Cross-Exchange Stock Arbitrage — Research Notes

**Authoritative spec:** [`CROSS_EXCHANGE_ARBITRAGE_STRATEGY.md`](CROSS_EXCHANGE_ARBITRAGE_STRATEGY.md) (unmodified original). These notes are an interpretation aid only. If they ever conflict with the spec, the spec wins. **Consult the spec before changing anything in `xarb/`.** Status: research and validation only, no live trading.

## 1. Understanding

Cross-exchange arbitrage targets price differences for the *same* security, or economically equivalent ones, across venues. It does not rely on statistical mean reversion; it relies on equivalence, a common currency, and executable prices on both sides. A visible gap is not an arbitrage: it must be large enough, executable at the needed size, valid in time, and positive after every cost. When the data cannot show that, the correct conclusion is **unverified** (spec §12), not "profitable".

Market structures (spec §2): same-security cross-venue (very short-lived; free end-of-day data cannot establish executability), dual-listed companies (e.g. London plus another market), ADR vs underlying (ratio, FX, depositary fees, conversion, settlement), and related-but-not-identical securities (relative-value, never "arbitrage").

## 2. Mathematical concepts

| Concept | Formula / rule | Pitfall |
|---|---|---|
| Currency normalisation | `P_A(USD) = P(GBP) × GBPUSD` | FX must be timestamp-aligned; stale FX invalidates the comparison. |
| Conversion ratio | `P_equivalent = R × P_underlying × FX` (direction depends on contract) | Ratio must come from authoritative metadata. Example: `(2 × 100)/10 = $20`. |
| Executable gross spread | `Sell Bid(B) − Buy Ask(A)`; pct = `/Buy Ask(A) × 100` | Never use last-traded prices or daily high/low as simultaneous prices. |
| Net profit | `Sell proceeds − Buy cost − All costs` | Costs modelled per venue: exchange fees, commission, spread, FX, taxes, depositary, transfer, borrow, impact, slippage. |
| Depth / VWAP | Consume book levels best-first until quantity is filled | Displayed top price rarely covers the size; without depth the result is only an estimate. |

## 3. Research methodology (per spec §§4–10)

1. **Instrument-equivalence registry** (spec §5): ISIN, exchange/MIC, currency, instrument type, share class, ADR ratio, underlying, hours, settlement, restrictions, source. Relationship classes: identical fungible, dual-listed, ADR/underlying, related-but-non-identical, unverified. Matching by company name is forbidden.
2. **Stage 1** validate equivalence, currencies, ratios, calendars. **Stage 2** discrepancy discovery: equivalent prices, gross spreads, frequency, duration, cheaper venue. **Stage 3** costs. **Stage 4** two-leg execution simulation (partial fills, depth consumption, delays, capital, unhedged exposure). **Stage 5** out-of-sample, regimes, trade sizes, cost sensitivity.
3. **Execution models** (spec §4): simultaneous legs are *not* simultaneous in practice (different speeds, partial fills, price moves between legs, residual exposure); pre-funded separate capital pools per market, with no instant transfer of cash or securities; shorting needs borrow availability and cost.
4. **Experiments** (spec §9): security/exchange combinations, trade size, liquidity, session, quote freshness, delay, fees, FX assumptions, slippage, book-consumption model, plus adverse cases (one leg fills, price moves against second leg, venue closes, FX moves, liquidity vanishes, instrument restricted). Retain failures.
5. **Classification of every opportunity** (spec §10): A verified executable (equivalent, timestamped, enough depth, positive net, feasible execution/settlement); B potential (missing execution info); C relative-value; D invalid (bad mapping, stale, unreliable FX, negative net, illiquid). Only A may be called verified executable, and still only as simulated evidence.
6. **Pass conditions** (spec §12): equivalence, timestamp accuracy, realistic executable pricing, positive net profit, liquidity, acceptable partial-fill/unhedged risk, feasible capital, cost/delay sensitivity, out-of-sample consistency. Insufficient free data means the strategy stays unverified.

## 4. Assumptions (explicit)

- Equivalence holds only where identifiers and ratios are verified against a named source; flags like `no_transfer` restrict execution to pre-funded pools.
- Timestamp resolution of the data bounds what can be claimed: with N-second bars, any leg fills no earlier than one bar after the signal.
- Fee, tax (e.g. UK stamp duty on purchases), borrow and transfer parameters are placeholders until replaced by broker/venue/tax schedules.
- Trading sessions follow local timezones/DST but no holiday calendars.
- Pool rebalancing is modelled as a cost; settlement and transfer lag are not.

## 5. Limitations

- Free daily candles cannot establish executability: venues close at different UTC times, so daily closes are non-synchronous and daily results are *preliminary price-discrepancy research* only.
- Twelve Data's free Basic plan has limited coverage, credits and WebSocket access; consolidated real-time quotes from every exchange must not be assumed. No bid/ask or order-book depth should ever be invented.
- Sub-bar (sub-second) opportunities, which professional participants capture, cannot be represented on coarse bars.
- Consolidated-vs-venue quote differences, broker routing, market-maker quotes and ATS liquidity (spec §2.1) require data not available on free feeds.
- Currency and settlement exposure reporting is approximate.
- Tax, depositary and conversion costs require instrument-specific verification.

## 6. Future backtesting requirements

1. Check actual Twelve Data entitlements and supported exchanges; write an exchange coverage report and data-quality report.
2. Obtain timestamped bid/ask quotes (ideally depth) from both venues, plus historical FX at quote timestamps. Without them, mark every experiment *data-limited* and the verdict *unverified*.
3. Build and verify the registry from authoritative ISIN/ADR-ratio/depositary metadata and record sources.
4. Use 3–5 years of the best timestamped data available; data quality outranks length. Trading calendars with holidays and half-days.
5. Venue-specific fee, tax, borrow, depositary and conversion schedules; settlement and transfer lag; pool rebalancing delays.
6. Run the spec §9 experiment matrix and adverse-condition tests, chronological train/validation/untouched-test split, test set consumed once per research decision.
7. Report all spec §8 metrics (profitability, opportunity quality, execution quality, risk) net of costs, with the deliverables in spec §11.
8. Only strategies passing the spec §12 conditions progress to independent paper trading.

## 7. Where this lives in the repo (cross-exchange arbitrage only)

Code: `xarb/`, `run_xarb.py`, `tests/test_xarb.py`. Design digest and status: `RESEARCH_XARB.md`. Synthetic validation outputs: `results_xarb/`. No real-market result exists yet; synthetic results validate machinery only.
