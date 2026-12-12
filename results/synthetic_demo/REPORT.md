# Stat-arb research report

**Data:** SYNTHETIC (seed=1, null=False). Validates machinery only; proves nothing about real markets.

## Verdict: FAIL — not validated

| Gate | Result | Detail |
|---|---|---|
| oos_net_positive | PASS | net=3975 sharpe=0.82 |
| drawdown | PASS | maxDD=-0.3% |
| trade_count | FAIL | n=7 |
| statistical_evidence | FAIL | t=1.09 p=0.1392 trials-adj p=1.0000 (n_trials=288) |
| param_robustness | PASS | 83% of validation grid net-Sharpe>0 |
| no_lookahead | PASS | truncation test |
| cost_sensitivity_2x | PASS | net@2x costs=3296 |
| regime_stability | PASS | 100% of year/vol regimes net-positive |

## Out-of-sample (untouched test) metrics, net of costs

| metric | value |
|---|---|
| n_days | 441 |
| net_profit | 3975 |
| net_roi | 0.003975 |
| ann_return | 0.002271 |
| cagr | 0.00227 |
| ann_vol | 0.002769 |
| sharpe | 0.8203 |
| sortino | 0.4209 |
| t_stat | 1.085 |
| max_drawdown | -0.002722 |
| cvar5_daily | -0.0003392 |
| exposure | 0.1088 |
| capital_utilisation | 0.01088 |
| avg_net_dollar_exposure | -0.0004511 |
| total_cost | 644.6 |
| profit_per_100_deployed | 20.87 |
| n_trades | 7 |
| win_rate | 0.7143 |
| avg_trade_return | 0.005678 |
| avg_win | 917.1 |
| avg_loss | -305.3 |
| reward_risk | 3.004 |
| profit_factor | 7.511 |
| worst_trade | -495.6 |
| losing_streak | 2 |
| avg_hold | 6.857 |
| median_hold | 5 |
| max_adverse_z | 2.398 |
| turnover_per_year | 0.8 |
| stop_rate | 0 |
| market_beta | -0.0008048 |
| market_corr | -0.03739 |

## Validation grid (288 configs tried; ALL logged in results/experiments.jsonl)

- configs with net Sharpe > 0: 78%
- best/median/worst Sharpe: 2.57 / 0.59 / -1.18

## Limitations
- Daily candles: execution profitability not proven; costs are assumptions.
- Only market beta/net-dollar exposure reported; sector/factor (momentum, size, value) exposures not computed.
- Fully reproducible via results/experiments.jsonl (config hash + data hash + git commit).