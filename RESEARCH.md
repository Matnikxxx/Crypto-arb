# Statistical Arbitrage — Study Notes, Design and Status

Scope: research/paper only. Rulebook sections referenced as §n.

## 1. What the rulebook demands (digest)
- **Edge claim must be earned, not assumed.** Correlation ≠ cointegration (§3.1–3.2); test with Engle-Granger, ADF, KPSS, Johansen; correct for multiple testing across thousands of pairs.
- **Causality everywhere.** Hedge ratio, mean, σ use only data ≤ t (§3.3, 3.5). Chronological 60/20/20 split + walk-forward; the final 20 % is touched once (§8).
- **Net of everything.** Spread, commission, slippage, impact, borrow, dividends, partial fills, delay (§9). Daily candles ⇒ results are *approximate* and never prove intraday profitability.
- **Report failures.** Every experiment and every rejected pair is retained (§8, §12).
- **Pass = ten simultaneous conditions** (§13); otherwise document the failure.

## 2. Where each requirement lives
| Rulebook | Code |
|---|---|
| §3.2 EG (both orderings, Bonferroni×2), ADF, KPSS, Johansen | `statarb/stats.py` |
| multiple testing (BH q-values, Holm) | `stats.bh_qvalues`, `discovery.screen_pairs` (m = pairs tested) |
| §3.3 static / rolling / expanding / Kalman hedge | `statarb/hedge.py` |
| §3.5 rolling z-score, §4 entry/exit/stop/max-hold/breakdown/vol-exit | `hedge.zscore`, `backtest.simulate` |
| §5 universe discovery, half-life, hedge stability, candidate DB incl. rejects | `discovery.py` → `results/candidates.csv` |
| §6 OU/half-life, max divergence, holding distribution | `stats.ou_fit`, `metrics.compute` |
| §7 Twelve Data client, cache, quota, entitlements, quality checks | `statarb/data.py` |
| §8 splits, walk-forward, grid, experiment log, test-set lock | `statarb/walkforward.py` → `results/experiments.jsonl` |
| §9 costs (spread, commission, slippage, sqrt-impact with ADV, borrow, HTB, fill ratio, delay≥1) | `config.Costs`, `backtest.py` |
| §10 metrics, regimes | `statarb/metrics.py` |
| §13 gates (OOS, DD, trades, trials-adjusted t-test, robustness, look-ahead, 2× costs, regimes) | `walkforward.assess` |
| Ground-truth validation | `statarb/synthetic.py`, `tests/` (13 tests) |

Run: `python run_research.py [--source synthetic|twelvedata] [--null]` · Tests: `pytest tests`.

## 3. Status — honest
- **No real-market result exists.** The sandbox blocks `api.twelvedata.com` and holds no API key, so the Twelve Data client is exercised only structurally (never against the live API) and **entitlements were not checked** (§7). Do that first: set `TWELVE_DATA_API_KEY`, run `python -m marketdata.collect --strategy statarb`, then `run_research.py --source local`.
- **Synthetic validation (machinery only)**: planted cointegrated pairs are recovered (≥3/4 with 504-day formation; only ~2/4 at 252 days — EG has low power on noisy spreads); a null universe yields zero accepted pairs (FDR works) and FAILs all profit gates; cost scaling lowers profit; accounting identity (daily P&L = trade P&L) holds; truncating future data changes no past P&L.
- Synthetic demo verdict is **FAIL** (`results/synthetic_demo/REPORT.md`): OOS net positive but only 7 trades and no trials-adjusted significance — the gates are doing their job. The 288-config grid is logged in full.

## 4. Known limitations / not yet done
- Real data not tested; survivorship bias unavoidable with current-constituent lists (needs point-in-time membership).
- Factor exposures (momentum/size/value/vol) and sector-neutral/beta-neutral construction not implemented; only market beta and net dollar exposure are reported (§11). PCA/residual/factor stat-arb (§2.2–2.3) is not implemented — pairs only.
- BH assumes independence/PRDS; pairs share stocks, so q-values are approximate.
- Adjusted prices (`adjust=all`) embed dividends; back-adjustment alters price levels, so log-level regressions are approximate. Short-dividend cost is therefore 0 by default.
- Execution assumes fills at the close ± assumed costs; no bid/ask history used.
- The trials-adjusted gate (Šidák over all configs) is conservative and ignores correlation between configs.
