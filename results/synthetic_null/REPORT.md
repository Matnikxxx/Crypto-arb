# Stat-arb research report

**Data:** SYNTHETIC (seed=1, null=True). Validates machinery only; proves nothing about real markets.

## Verdict: FAIL — not validated

| Gate | Result | Detail |
|---|---|---|
| oos_net_positive | FAIL | net=0 sharpe=0.00 |
| drawdown | PASS | maxDD=0.0% |
| trade_count | FAIL | n=0 |
| statistical_evidence | FAIL | t=0.00 p=0.5000 trials-adj p=1.0000 (n_trials=288) |
| param_robustness | FAIL | 0% of validation grid net-Sharpe>0 |
| no_lookahead | PASS | truncation test |
| cost_sensitivity_2x | FAIL | net@2x costs=0 |
| regime_stability | FAIL | 0% of year/vol regimes net-positive |

## Out-of-sample (untouched test) metrics, net of costs

| metric | value |
|---|---|
| n_days | 441 |
| net_profit | 0 |
| net_roi | 0 |
| ann_return | 0 |
| cagr | 0 |
| ann_vol | 0 |
| sharpe | 0 |
| sortino | 0 |
| t_stat | 0 |
| max_drawdown | 0 |
| cvar5_daily | 0 |
| exposure | 0 |
| capital_utilisation | 0 |
| avg_net_dollar_exposure | 0 |
| total_cost | 0 |
| profit_per_100_deployed | 0 |
| n_trades | 0 |
| market_beta | 0 |
| market_corr | nan |

## Validation grid (288 configs tried; ALL logged in results/experiments.jsonl)

- configs with net Sharpe > 0: 0%
- best/median/worst Sharpe: 0.00 / 0.00 / 0.00

## Limitations
- Daily candles: execution profitability not proven; costs are assumptions.
- Only market beta/net-dollar exposure reported; sector/factor (momentum, size, value) exposures not computed.
- Fully reproducible via results/experiments.jsonl (config hash + data hash + git commit).