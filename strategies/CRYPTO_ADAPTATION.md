# Research revision: crypto adaptation of the two strategy specifications

**Status:** documented research revision, as required by `CLAUDE.md`.
**Date:** 2026-12-12.

## Scope

The two originals stay untouched and authoritative for methodology:
- `STATISTICAL_ARBITRAGE_STRATEGY.md`
- `CROSS_EXCHANGE_ARBITRAGE_STRATEGY.md`

They were written for stocks. The repository is now cryptocurrency-only. This file records, with reasons, how each spec maps to crypto spot markets, and where the implementation deviates from it.

## Cross-exchange arbitrage

| Spec item | Crypto mapping | Reason |
|---|---|---|
| §1 "equivalent securities in different markets" | The same spot pair (canonical base and quote, active) on different exchanges | Crypto spot pairs are fungible across exchanges only when base and quote match exactly |
| §1.3 "convert prices into a common currency" | **Not done.** USD, USDT and USDC are never converted or merged. One quote per portfolio. | Stablecoin pegs drift and carry their own risk. Conversion would add an unmodelled FX leg. |
| §1.4 "share ratios, instrument differences" | Not applicable to spot. Derivatives are excluded (contract size and settlement differ). | - |
| §2 types (ADR, dual listing, ...) | Only "identical fungible instrument" applies | No ADR or dual-listing equivalents in crypto spot |
| §5 equivalence classes | Class 1 only (identical fungible). Symbols that merely look alike are never grouped, and Gemini markets with unknown status are excluded. | The spec requires a verified registry: `marketdata.universe.cross_exchange_groups` |
| Settlement and transfer | Pre-funded inventory is the default. The transfer mode models fee, delay and price risk, and its result is **class B** because withdrawal and deposit status cannot be verified from public endpoints. | The spec forbids assuming instant settlement. |
| §10 classes | A (executable, net > 0 after book walk, fees, buffer and latency risk), B (transfer path unverified), D (invalid, reason recorded). **Class C is not produced.** | Class C (related, non-identical instruments) is relative value, which is the statarb family. Keeping the families separate follows `CLAUDE.md`. |
| §6 data | Recorded order-book snapshots are needed for executable research. Candle-close comparison is labelled INDICATIVE ONLY. | Candle closes are not simultaneous executable quotes. |

## Statistical arbitrage

| Spec item | Crypto mapping | Reason |
|---|---|---|
| Universe (§5) | Spot pairs on one exchange, one quote currency | Avoids cross-exchange and quote-currency noise inside a pair |
| §5.8 spread stability | Half-sample mean shift (> 1 sd) and variance ratio (outside [1/3, 3]) on the training spread | **Deviation:** the CUSUM-OLS test (`breaks_cusumolsresid`) was tried and dropped. It assumes iid residuals, while a mean-reverting spread is autocorrelated by construction. In tests it rejected every genuinely cointegrated synthetic pair. |
| §5.6 multiple testing | Benjamini-Hochberg FDR on Engle-Granger p-values. Holm is available in `statarb.stats`. | FDR is the less conservative choice for a screening funnel. The gates still require q ≤ `fdr_alpha`. |
| Short selling | Spot cannot short. With `allow_short=true`, short legs are modelled as margin or perpetual shorts with a daily financing cost and labelled as an assumption. `allow_short=false` gives spot-only trading. | Crypto spot accounts have no stock-borrow equivalent. Funding rates are not modelled. |
| §8 walk-forward | Folds over the second half of train plus validation, then one untouched test split, with test-window reuse tracking | Implements the spec's re-estimate-and-test loop without contaminating the final test |
| §13 pass conditions | Implemented as the research gates (`docs/STRATEGY_RESEARCH.md`) | - |
| Trading hours and corporate actions | Not applicable: 24/7 markets, no splits or dividends | - |

## Common

- Costs: taker fees per exchange (CCXT-reported, else default), slippage from book walking (xarb) or the candle slippage model (statarb), and latency.
- No strategy is called profitable without passing the gates on an untouched window, and even then only as "simulated evidence".
