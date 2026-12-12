# Cross-exchange arbitrage research report

**Data:** SYNTHETIC two-venue dual listing (seed=1, null=False, top_only=True); data_mode=`top`. Machinery validation only — proves nothing about real markets.

## Verdict: UNVERIFIED

| Gate | Result | Detail |
|---|---|---|
| instrument_equivalence_verified | PASS | DUAL_LISTED |
| executable_pricing_depth | FAIL | data_mode=top |
| timestamp_quality | PASS | median quote age 0s |
| net_positive_oos | PASS | net=477 |
| significance_trials_adjusted | PASS | n=91 t=6.51 adj p=0.0000 trials=144 |
| liquidity_completion | FAIL | both-leg completion 56% |
| unhedged_exposure | FAIL | max residual $10,000 |
| capital_feasible | PASS | capital $500,000, ROI 0.10% |
| cost_sensitivity_2x | PASS | net@2x=23 |
| delay_sensitivity_3x | PASS | net@3x delay=477 |
| oos_consistency | FAIL | 100% of test quarters positive; 21% validation grid positive |

## Classification of detected opportunities (test segment)

| class   | reason                       |   n |
|:--------|:-----------------------------|----:|
| B       | data_limited_top             |  60 |
| D       | busy_cooldown                |   1 |
| D       | negative_net_after_execution |  31 |
| D       | negative_net_top_of_book     | 476 |
| D       | no_session_overlap           | 108 |

## Execution outcomes (test segment)

| status       |   n |
|:-------------|----:|
| both         |  51 |
| one_leg      |  24 |
| no_liquidity |   9 |
| partial      |   7 |

## Test metrics (net of costs)

| metric | value |
|---|---|
| mode | top |
| relationship | DUAL_LISTED |
| capital | 5e+05 |
| n_detected | 676 |
| n_class_A | 0 |
| n_class_B | 60 |
| n_class_C | 0 |
| n_class_D | 616 |
| median_duration_s | 10 |
| avg_discrepancy_bps | 10.89 |
| n_executable | 91 |
| n_exec | 91 |
| gross_profit | 1020 |
| net_profit | 476.9 |
| net_roi | 0.0009537 |
| ann_return | 0.005196 |
| avg_profit_per_exec | 5.24 |
| profit_per_100_invested | 0.09537 |
| profit_factor | 5.225 |
| avg_net_spread_bps | 18.76 |
| pct_profitable_after_costs | 0.6593 |
| sharpe | 7.618 |
| max_drawdown | -7.424e-05 |
| worst_execution | -21.43 |
| buy_fill_rate | 0.8899 |
| sell_fill_rate | 0.6224 |
| both_leg_completion | 0.5604 |
| partial_fill_rate | 0.07692 |
| failed_rate | 0.3626 |
| avg_slippage_bps | 2.107 |
| avg_delay_s | 19.01 |
| max_residual_usd | 1e+04 |
| unhedged_usd_seconds | 9.736e+06 |
| t_stat | 6.515 |
| foreign_ccy_exposure_frac | 0.5 |
| settlement_mismatch_days | None |

## Grid: 144 configs tried (all in experiments.jsonl); validation net>0: 21%

## Limitations
- 10s bars: min delay one bar; sub-second opportunities not representable.
- Session calendars have no holidays/half-days.
- Pool rebalancing is instantaneous (settlement/transfer lag not modelled; cost only).
- Tax (UK stamp duty) rates are assumptions; verify per instrument.
- Synthetic latent-price process; real venue microstructure differs.