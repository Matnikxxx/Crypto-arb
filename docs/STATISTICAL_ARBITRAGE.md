# Statistical arbitrage / pairs (`statarb/`)

The methodology is `strategies/STATISTICAL_ARBITRAGE_STRATEGY.md`. Its crypto mapping is `strategies/CRYPTO_ADAPTATION.md`. This engine is separate from `xarb/` and shares only the backtest engine, broker, portfolio and risk manager.

## Scope

- One pair trades on one exchange in one quote currency, for example ETH/USDT and BTC/USDT on OKX.
- Mixed quote currencies are rejected (`backtest.run.run_pairs`).

## Pair discovery (`statarb/discovery.py::screen_pairs`)

Discovery runs on the **training window only**. Correlation is a pre-filter, not evidence: correlated assets are not assumed to be cointegrated.

| Step | Test | Rejection verdict |
|---|---|---|
| 1 | Log-price correlation ≥ `statarb.corr_min` | `low_correlation` |
| 2 | Engle-Granger (both directions; best kept), p-values corrected by Benjamini-Hochberg FDR at `fdr_alpha` | `not_cointegrated_fdr` |
| 3 | ADF on the spread at `adf_alpha`; optional KPSS (`require_kpss`) | `spread_not_stationary` |
| 4 | OU half-life in [`halflife_min`, `halflife_max`] bars | `half_life_out_of_range` |
| 5 | Hedge-ratio drift between halves ≤ `beta_drift_max` | `unstable_hedge_ratio` |
| 6 | Spread stability: half-sample mean shift ≤ 1 sd and variance ratio in [1/3, 3] | `structural_break` |
| - | Johansen trace rank is reported as extra evidence | - |

At most `max_pairs` pairs are kept, with at most `max_pairs_per_asset` per asset.

The CUSUM-OLS break test was dropped: it assumes iid residuals and rejected every mean-reverting spread. See `strategies/CRYPTO_ADAPTATION.md`.

## Spread model (`statarb/signals.py::SpreadModel`)

- Spread types: `ratio`, `log`, or `hedge` (ln Py − α − β ln Px).
- Hedge methods:
  - `static`: fitted on the training window only.
  - `rolling`: over `lookback` bars.
  - `expanding`.
  - `kalman`.
- Z-score: the spread versus its rolling mean and sd over `lookback`.
- The model is updated one bar at a time and never sees future bars. A test checks prefix invariance: the values for the first N bars do not change when more bars are appended.

## Strategy (`statarb/strategy.py::PairsStrategy`)

**Entry.** |z| ≥ `z_entry` and |z| < `z_stop`.
- z > 0: short the spread (sell Y, buy β·X).
- z < 0: long the spread.
- Legs are sized by `pair_notional_pct` of equity and the hedge ratio.

**Exits:**
- `mean_revert`: z crosses `z_exit`.
- `stop_loss`: |z| ≥ `z_stop`.
- `max_hold`: `max_hold_bars` reached.
- `model_invalid`: z unavailable.

**Skips:**
- `nonpositive_hedge_ratio`.
- `short_leg_not_allowed`: when `allow_short = false`, any trade needing a short is skipped.

**Leg risk.**
- Legs are separate orders that can fill at different times or partially.
- A residual imbalance is repaired up to `max_repair_attempts` times.
- If it is still unhedged, the position is flattened with exit reason `unhedged_leg_unwound`.

**Warm-up.** No entries before `trade_from` (backtests), or while `warming` (paper trading).

## Short legs: a modelled assumption

Spot exchanges cannot short. With `allow_short = true`, a negative balance is allowed and charged `short_cost_bps_per_day` of financing. This stands in for margin or perpetual-swap short legs. Every report labels it as an assumption. Funding-rate history, borrow availability and liquidation are **not** modelled. For spot-only realism, set `statarb.allow_short=false`.
