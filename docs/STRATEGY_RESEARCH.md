# Strategy research (`research/`)

```
python -m research.run --family statarb|xarb|both [--exchange okx --timeframe 1h --assets BTC,ETH,...]
                       [--search grid|random --n-random 40 --workers 2 --capital 100 --set research.wf_folds=4]
```

Reports are saved as `results/research/research-<family>-<timestamp>.json`, with the verdict in the summary index. "PASS" means only "paper-trading candidate on simulated evidence". It is never a claim of real profitability.

## Statistical arbitrage (`research/statarb_research.py`)

1. **Universe.** Up to all stored series on one exchange and timeframe that share one quote currency.
2. **Chronological split.**
   - Train: `train_frac`, 60 % by default.
   - Validation: `val_frac`, 20 %.
   - Test: the remaining 20 %, untouched.
   - No shuffling.
3. **Discovery on train only.** See `docs/STATISTICAL_ARBITRAGE.md`. If no pair passes, the verdict is `FAIL: no pair passed the statistical screens`.
4. **Parameter search.**
   - Search is a full grid (`research.statarb_grid`) or a seeded random sample of it.
   - Configs with `z_exit < z_entry < z_stop` violated are dropped.
   - Each pair × config is backtested on `wf_folds` walk-forward folds spanning the second half of train plus validation. The model warms up before each fold.
   - Runs in parallel processes.
5. **Score.**
   - Eligible configs have ≥ `min_trades` out-of-fold trades and positive out-of-fold net PnL.
   - Score = `mean fold Sharpe × fraction of positive folds − 2 × |worst fold drawdown|`.
   - Ineligible configs score −∞.
   - Neighbour stability = the share of grid neighbours (one step in one parameter) that are also eligible.
6. **Untouched test.**
   - The top `top_k` configs are run once on the test split, with warm-up taken before it and no entries before it.
   - Sensitivity runs: fees ×0.5, ×1, ×1.5 and ×2; slippage 0, 10 and 20 bps.
   - Regime breakdown: trend and volatility regimes from past-only data.
7. **Test-window reuse.**
   - `results/research/test_locks.json` records which selection first used each test window.
   - Evaluating a *different* selection on the same window sets `test_window_reused`, and the `fresh_test_window` gate fails.

### Gates (all must pass)

| Gate | Condition |
|---|---|
| positive_net_test | Net PnL on the test split > 0 |
| enough_test_trades | ≥ max(3, min_trades / 2) test trades |
| acceptable_drawdown | \|max DD\| ≤ `risk.max_drawdown_pct` |
| statistical_evidence | FDR q ≤ `statarb.fdr_alpha` |
| parameter_robustness | Neighbour stability ≥ 0.5 |
| cost_sensitivity | Still positive with fees ×2, and with 10 bps slippage |
| regime_stability | Positive in ≥ 2 regimes with ≥ 2 trades each |
| walk_forward_consistency | ≥ 50 % of folds positive |
| fresh_test_window | Test window not reused by another selection |
| no_lookahead | Holds by construction (incremental model, engine ordering) and is covered by tests |

## Cross-exchange arbitrage (`research/xarb_research.py`)

- **Executable research** needs recorded order books from `marketdata.capture` (the collection workflow's `record_books_minutes` input). Paper trading does not store its snapshots.
  - The `research.xarb_grid` (min net edge, max notional, latency) is evaluated on the first 60 % of the recording.
  - Eligible configs must have positive arbitrage PnL. Among them, the one robust to the *higher* latency is preferred.
  - That config is run once on the remaining 40 %, with fees ×1.5 and ×2 and latency ×2 sensitivity runs.
  - Gates: positive holdout arbitrage PnL, ≥ 5 holdout trades, fee ×2 still positive, latency ×2 still positive, acceptable drawdown, and a recording of at least 6 hours.
- **Indicative research** compares candle closes across exchanges (gap distribution versus round-trip cost). It is labelled `INDICATIVE ONLY: candle closes are not simultaneous executable bid/ask prices; no profitability claim is made`.
- **Verdicts.** Without recorded books the verdict is `UNVERIFIED`. With books it is `PASS` or `FAIL: <failed gates>`.

## Interpreting results

Most configurations should fail, and that is the system working. Small capital (100 USDT) makes minimum order sizes and fixed costs bind. The capital examples (100, 1,000 and 10,000) in reports scale linearly and are labelled as such: real depth, fees and market impact do not scale linearly.
