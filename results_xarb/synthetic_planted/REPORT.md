# Cross-exchange arbitrage research report

**Data:** SYNTHETIC two-venue dual listing (seed=1, null=False, top_only=False); data_mode=`depth`. Machinery validation only — proves nothing about real markets.

## Verdict: FAIL

| Gate | Result | Detail |
|---|---|---|
| instrument_equivalence_verified | PASS | DUAL_LISTED |
| executable_pricing_depth | PASS | data_mode=depth |
| timestamp_quality | PASS | median quote age 0s |
| net_positive_oos | PASS | net=1929 |
| significance_trials_adjusted | PASS | n=81 t=5.89 adj p=0.0000 trials=144 |
| liquidity_completion | FAIL | both-leg completion 56% |
| unhedged_exposure | FAIL | max residual $50,000 |
| capital_feasible | PASS | capital $500,000, ROI 0.39% |
| cost_sensitivity_2x | PASS | net@2x=41 |
| delay_sensitivity_3x | PASS | net@3x delay=1929 |
| oos_consistency | FAIL | 100% of test quarters positive; 33% validation grid positive |

## Classification of detected opportunities (test segment)

| class   | reason                       |   n |
|:--------|:-----------------------------|----:|
| A       |                              |  45 |
| B       | incomplete_execution_one_leg |   2 |
| B       | incomplete_execution_partial |   5 |
| D       | insufficient_liquidity       |  42 |
| D       | negative_net_after_execution |  26 |
| D       | negative_net_top_of_book     | 445 |
| D       | no_inventory                 |   3 |
| D       | no_session_overlap           | 108 |

## Execution outcomes (test segment)

| status       |   n |
|:-------------|----:|
| both         |  45 |
| one_leg      |  20 |
| no_liquidity |   8 |
| partial      |   5 |
| no_inventory |   3 |

## Test metrics (net of costs)

| metric | value |
|---|---|
| mode | depth |
| relationship | DUAL_LISTED |
| capital | 5e+05 |
| n_detected | 676 |
| n_class_A | 45 |
| n_class_B | 7 |
| n_class_C | 0 |
| n_class_D | 624 |
| median_duration_s | 10 |
| avg_discrepancy_bps | 10.89 |
| n_executable | 78 |
| n_exec | 81 |
| gross_profit | 4065 |
| net_profit | 1929 |
| net_roi | 0.003857 |
| ann_return | 0.02101 |
| avg_profit_per_exec | 23.81 |
| profit_per_100_invested | 0.3857 |
| profit_factor | 5.309 |
| avg_net_spread_bps | 18.56 |
| pct_profitable_after_costs | 0.642 |
| sharpe | 7.26 |
| max_drawdown | -0.0003265 |
| worst_execution | -94.2 |
| buy_fill_rate | 0.8486 |
| sell_fill_rate | 0.5894 |
| both_leg_completion | 0.5556 |
| partial_fill_rate | 0.06173 |
| failed_rate | 0.3827 |
| avg_slippage_bps | 3.043 |
| avg_delay_s | 18.27 |
| max_residual_usd | 5e+04 |
| unhedged_usd_seconds | 3.877e+07 |
| t_stat | 5.886 |
| foreign_ccy_exposure_frac | 0.5 |
| settlement_mismatch_days | None |

## Grid: 144 configs tried (all in experiments.jsonl); validation net>0: 33%

## Limitations
- 10s bars: min delay one bar; sub-second opportunities not representable.
- Session calendars have no holidays/half-days.
- Pool rebalancing is instantaneous (settlement/transfer lag not modelled; cost only).
- Tax (UK stamp duty) rates are assumptions; verify per instrument.
- Synthetic latent-price process; real venue microstructure differs.