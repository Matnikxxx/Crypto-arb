# Cross-exchange arbitrage research report

**Data:** SYNTHETIC two-venue dual listing (seed=1, null=True, top_only=False); data_mode=`depth`. Machinery validation only — proves nothing about real markets.

## Verdict: FAIL

| Gate | Result | Detail |
|---|---|---|
| instrument_equivalence_verified | PASS | DUAL_LISTED |
| executable_pricing_depth | PASS | data_mode=depth |
| timestamp_quality | PASS | median quote age 0s |
| net_positive_oos | FAIL | net=0 |
| significance_trials_adjusted | FAIL | n=0 t=0.00 adj p=1.0000 trials=144 |
| liquidity_completion | FAIL | both-leg completion 0% |
| unhedged_exposure | FAIL | max residual $0 |
| capital_feasible | FAIL | capital $500,000, ROI 0.00% |
| cost_sensitivity_2x | FAIL | net@2x=0 |
| delay_sensitivity_3x | FAIL | net@3x delay=0 |
| oos_consistency | FAIL | 0% of test quarters positive; 0% validation grid positive |

## Classification of detected opportunities (test segment)

| class   | reason                   |   n |
|:--------|:-------------------------|----:|
| D       | negative_net_top_of_book | 343 |
| D       | no_session_overlap       |  59 |
| D       | stale_quote              |   1 |

## Execution outcomes (test segment)

no executions

## Test metrics (net of costs)

| metric | value |
|---|---|
| mode | depth |
| relationship | DUAL_LISTED |
| capital | 5e+05 |
| n_detected | 403 |
| n_class_A | 0 |
| n_class_B | 0 |
| n_class_C | 0 |
| n_class_D | 403 |
| median_duration_s | 10 |
| avg_discrepancy_bps | 2.622 |
| n_executable | 0 |
| n_exec | 0 |
| net_profit | 0 |
| gross_profit | 0 |
| net_roi | 0 |
| sharpe | 0 |
| t_stat | 0 |
| max_drawdown | 0 |

## Grid: 144 configs tried (all in experiments.jsonl); validation net>0: 0%

## Limitations
- 10s bars: min delay one bar; sub-second opportunities not representable.
- Session calendars have no holidays/half-days.
- Pool rebalancing is instantaneous (settlement/transfer lag not modelled; cost only).
- Tax (UK stamp duty) rates are assumptions; verify per instrument.
- Synthetic latent-price process; real venue microstructure differs.