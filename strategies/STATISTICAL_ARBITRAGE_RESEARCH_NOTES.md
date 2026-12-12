# Statistical Arbitrage — Research Notes

**Authoritative spec:** [`STATISTICAL_ARBITRAGE_STRATEGY.md`](STATISTICAL_ARBITRAGE_STRATEGY.md) (unmodified original). These notes are an interpretation aid only. If they ever conflict with the spec, the spec wins. **Consult the spec before changing anything in `statarb/`.** Status: research and validation only, no live trading.

## 1. Understanding

Stat arb trades *relative* mispricing, not direction. Find securities whose prices are statistically linked, measure how far the link is stretched, bet on reversion with hedged long/short legs, and prove the link persists out-of-sample after costs. It is not risk-free: links can break permanently (earnings, sector change, regime shift). The expected conclusion may well be "no edge" (spec §14).

Three families (spec §2): **pairs** (two securities, cointegration-based; implemented), **multi-stock** (PCA / residual / clustering / cross-sectional mean reversion; *not implemented*), **factor-based** (residual of a multi-factor model; *not implemented*).

## 2. Mathematical concepts

| Concept | Definition / use | Pitfall |
|---|---|---|
| Correlation | `Cov(X,Y)/(σXσY)`, in [-1, 1] | Does not imply cointegration; never select pairs on it alone. Used only as a cheap prefilter. |
| Cointegration | `Y = α + βX + ε`, ε stationary although Y, X are not | Needs Engle-Granger critical values (not plain ADF on residuals); Johansen for >2 series. |
| Hedge ratio β | OLS; also rolling, expanding, Kalman (time-varying) | Must use only data ≤ t. |
| Spread | `Y − α − βX` (log prices preferred; must be justified) | Back-adjusted prices alter levels. |
| Z-score | `(Spread − μ(t)) / σ(t)`, rolling window | Window choice is a parameter; no future data. |
| ADF / KPSS | ADF H0 = unit root; KPSS H0 = stationary | Report statistic, p-value, assumptions together. |
| Half-life | OU/AR(1): `Δs = a + b·s₋₁`, `φ=1+b`, HL `= ln2 / −lnφ` | Model assumption, not market truth. |
| Multiple testing | N pairs → many false positives (BH/Holm/Bonferroni) | Pairs share securities; dependence makes BH approximate. |

## 3. Research methodology (per spec §§5–8, 13)

1. Eligible universe → coverage and liquidity checks.
2. Correlation prefilter → cointegration screening (EG both orderings) → multiple-testing correction.
3. Hedge ratio, spread stability, half-life, ranking. Keep **all** tested pairs with rejection reasons.
4. Signals: entry/exit/stop Z, max holding period, cointegration-breakdown and volatility-regime exits, exposure caps.
5. Chronological 60/20/20 split plus walk-forward (estimate → test next block → roll). Test segment touched once.
6. Grid over entry/exit Z, windows, hedge method, stops, holding period, universe size, regimes, liquidity, sizing. **Retain failed experiments.**
7. Costs: spread, commission, slippage, impact, borrow, short dividends, partial fills, delay. Never assume unlimited liquidity.
8. Metrics (spec §10), all net of costs. Portfolio construction and exposure reporting (spec §11).
9. Pass only if **all** spec §13 conditions hold: positive net OOS, acceptable drawdown, enough trades, statistical evidence, parameter robustness, no look-ahead, cost-sensitivity, regime stability.

## 4. Assumptions (explicit)

- Spreads, if stationary, are approximately OU-like and the relationship persists beyond the formation window — to be *tested*, not assumed.
- Daily bars are adequate for the research question; fills at the close after a ≥1-bar delay.
- Cost parameters (bps for spread/commission/slippage/impact, borrow) are placeholders until replaced with broker/venue data.
- Adjusted prices (`adjust=all`) embed dividends, so short-dividend cost is set to 0; this must be revisited if unadjusted prices are used.
- Equal capital per pair slot; fixed capital base (no compounding).

## 5. Limitations

- Survivorship bias if the universe is built from current listings; point-in-time constituents are required.
- Daily-candle results are approximate and do not prove intraday execution profitability (spec §9).
- Benjamini-Hochberg under dependence is approximate; Šidák over configs tried is conservative and ignores config correlation.
- Engle-Granger power is low on ~252-day windows with noisy spreads; longer formation windows trade power against stationarity of the relationship.
- Only market beta and net-dollar exposure are reported; sector, momentum, size, value, volatility exposures are not yet computed.
- Short availability and borrow rates are flat assumptions; hard-to-borrow handling is a symbol list only.

## 6. Future backtesting requirements

1. Obtain Twelve Data entitlements; document plan, adjustment mode, history depth (5–10 years daily).
2. Point-in-time universe (delistings, constituent history) to remove survivorship bias.
3. Data-quality pass: duplicates, gaps vs exchange calendars, split/dividend consistency, currency consistency.
4. Run on liquid US equities and ETFs (candidates in spec §5 are *candidates only*): KO/PEP, V/MA, XOM/CVX, HD/LOW, JPM/BAC.
5. Implement the missing families: PCA/residual, factor-residual, clustering; beta-/sector-neutral construction; full factor-exposure reporting.
6. Historical bid/ask or conservative per-stock spread model; real borrow-fee data.
7. Parameter-sensitivity surfaces, regime breakdown (volatility, year), cost-multiple sensitivity, trade-count adequacy.
8. Reproducibility: saved config hash, data hash, git commit for every experiment; one-time test-set evaluation per research decision, with any re-run recorded as a documented revision.
9. Only a strategy passing every §13 condition may progress to independent paper trading.

## 7. Where this lives in the repo (statistical arbitrage only)

Code: `statarb/`, `run_research.py`, `tests/test_framework.py`. Design digest and status: `RESEARCH.md`. Synthetic validation outputs: `results/`. No real-market result exists yet; synthetic results validate machinery only.
