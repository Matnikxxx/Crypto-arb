STATISTICAL ARBITRAGE — RESEARCH, MATHEMATICAL FRAMEWORK AND BACKTESTING RULEBOOK

Purpose: This document defines the statistical arbitrage strategy that the research agent must study, understand, investigate, backtest and eventually implement in a paper-trading environment.

Status: Research and validation only. No live trading.

---

1. What is Statistical Arbitrage?

Statistical arbitrage (Stat Arb) is a quantitative trading approach that identifies statistically significant relationships between financial instruments and attempts to profit when their observed relationships deviate from their expected behaviour.

Unlike traditional directional trading, which attempts to predict whether an individual stock will rise or fall, statistical arbitrage focuses on relative pricing, statistical relationships, expected returns and the probability of convergence.

The central idea is that certain stocks, portfolios or groups of stocks may exhibit predictable relationships over time.

When those relationships temporarily deviate from their expected values, a trading opportunity may exist.

The strategy attempts to:

1. Discover statistically meaningful relationships.
2. Measure deviations from expected relationships.
3. Determine whether those deviations are likely to revert.
4. Construct positions that exploit the expected reversion.
5. Control exposure and transaction costs.
6. Validate that the relationship persists outside the historical training sample.

Statistical arbitrage does NOT guarantee risk-free profit.

Relationships can break permanently because of earnings, industry changes, economic conditions, company-specific events or changing market regimes.

---

2. Main Statistical Arbitrage Approaches

The research agent must investigate multiple approaches instead of assuming that one implementation represents all statistical arbitrage.

2.1 Pairs-Based Statistical Arbitrage

Pairs trading is one of the most established forms of statistical arbitrage.

It identifies two securities whose prices exhibit a sufficiently stable long-term statistical relationship.

Example:

- Coca-Cola (KO)
- PepsiCo (PEP)

These companies operate in related industries and may exhibit related market behaviour.

However, business similarity and price correlation do not establish cointegration. The relationship must be tested statistically.

The strategy estimates a relationship between the securities and calculates a spread.

If the spread becomes unusually positive:

- The relatively expensive security may be shorted.
- The relatively inexpensive security may be bought.

If the spread becomes unusually negative, the opposite positions may be taken.

The strategy closes positions when the spread returns towards its expected level.

2.2 Multi-Stock Statistical Arbitrage

This approach expands beyond two securities.

The system investigates a universe of stocks to identify pricing inefficiencies across multiple securities.

Potential techniques include:

- Principal Component Analysis (PCA).
- Statistical factor models.
- Residual return modelling.
- Cross-sectional mean reversion.
- Clustering.
- Multi-stock portfolio optimisation.
- Market-neutral portfolio construction.

For example, the system could examine 100–500 liquid stocks and investigate whether individual stock returns deviate significantly from their estimated market, industry and statistical factors.

A residual that becomes unusually positive or negative may indicate a potential relative-value opportunity.

The system must test whether the residual is predictable and whether that predictability survives transaction costs.

2.3 Factor-Based Statistical Arbitrage

The system can investigate relationships between individual stocks and broader market factors.

Possible factors include:

- Market returns.
- Industry returns.
- Momentum.
- Size.
- Value.
- Volatility.
- Quality.
- Liquidity.

A stock's return can be modelled using multiple explanatory factors.

The unexplained component, or residual, can then be investigated for mean-reversion opportunities.

The agent must distinguish genuine residual predictability from ordinary market exposure.

---

3. Mathematical Foundations

The agent must understand and implement the following concepts.

3.1 Correlation

Correlation measures the strength and direction of a linear relationship between two variables.

Pearson correlation:

corr(X,Y) = Cov(X,Y) / (σX × σY)

Correlation ranges from -1 to +1.

Important:

High correlation does NOT establish cointegration.

Two stocks can move together while their price spread remains non-stationary.

The agent must never select trading pairs using correlation alone.

3.2 Cointegration

Cointegration is a fundamental concept in pairs-based statistical arbitrage.

Two non-stationary price series may form a linear combination that is stationary.

A simplified relationship is:

Y(t) = α + βX(t) + ε(t)

Where:

- Y(t): First security's price.
- X(t): Second security's price.
- α: Intercept.
- β: Hedge ratio.
- ε(t): Residual spread.

The objective is to determine whether the estimated residual is stationary.

Required tests:

- Engle-Granger two-step cointegration test.
- Johansen cointegration test for multiple securities.
- Augmented Dickey-Fuller (ADF) test.
- KPSS stationarity test.

The agent must report test statistics, p-values, assumptions and limitations.

It must also avoid repeatedly searching thousands of pairs and selecting apparently significant relationships without correcting for multiple hypothesis testing.

3.3 Hedge Ratio

The hedge ratio determines the relative quantity of each security in a trading pair.

A basic estimation method is ordinary least squares (OLS).

However, the agent must investigate:

- Rolling OLS.
- Expanding-window OLS.
- Dynamic hedge ratios.
- Kalman filtering.

The hedge ratio must only use information available at the time of the simulated trade.

Future data must never influence historical hedge-ratio estimates.

3.4 Spread Calculation

A basic spread:

Spread(t) = Y(t) - α - βX(t)

The system should also investigate log-price relationships and return-based models where appropriate.

The chosen model must be statistically justified.

3.5 Z-Score

The Z-score measures how far the spread is from its estimated mean.

Z(t) = [Spread(t) - μ(t)] / σ(t)

Where:

- Spread(t): Current spread.
- μ(t): Estimated historical mean.
- σ(t): Estimated historical standard deviation.

The agent must investigate different rolling windows and avoid using future observations when calculating historical statistics.

Example candidate rules:

Condition| Possible action
Z-score above +2| Short spread
Z-score below -2| Long spread
Z-score approaches 0| Close position
Z-score above +3.5 or below -3.5| Investigate extreme-risk exit

These are experimental starting parameters, not guaranteed optimal rules.

The agent must test alternative thresholds rather than assuming these values are profitable.

---

4. Trading Logic

The agent must implement independently testable trading rules.

Long Spread

When the spread is significantly below its expected value:

- Buy the relatively undervalued security.
- Short the relatively overvalued security.
- Size positions using the hedge ratio and chosen risk model.

Short Spread

When the spread is significantly above its expected value:

- Short the relatively overvalued security.
- Buy the relatively undervalued security.

Exit Conditions

Investigate:

- Mean-reversion exit.
- Z-score exit threshold.
- Maximum holding period.
- Stop-loss.
- Cointegration breakdown.
- Volatility regime change.
- Maximum portfolio exposure.

A position must not remain open indefinitely simply because the spread has not reverted.

The system must also model the risk that the spread moves further away from its historical mean.

---

5. Universe Discovery

The agent must investigate automated stock-pair discovery.

Initial universe:

- Liquid US equities.
- Major ETFs.
- Sector-related securities.
- Companies with sufficiently long historical price records.

Potential candidate pairs:

- KO / PEP.
- V / MA.
- XOM / CVX.
- HD / LOW.
- JPM / BAC.

These are research candidates, not pre-approved trading pairs.

The system should:

1. Build a list of eligible instruments.
2. Check historical coverage.
3. Check trading volume and liquidity.
4. Calculate correlations.
5. Perform cointegration screening.
6. Apply multiple-testing corrections.
7. Calculate hedge ratios.
8. Measure spread stability.
9. Estimate half-life.
10. Rank statistically valid candidates.

Pairs must be periodically reassessed.

A pair that was cointegrated historically may stop being suitable.

---

6. Mean-Reversion Analysis

The agent must investigate whether deviations actually revert.

Important measurements:

Half-life

Estimate the time required for a deviation to decay by approximately 50%, under the fitted mean-reversion model.

Spread stationarity

Investigate whether the spread behaves like a stationary process.

Mean-reversion speed

Estimate how quickly deviations typically converge.

Maximum divergence

Measure the worst spread movement before reversion or exit.

Holding-period distribution

Determine how long positions remain open.

The agent must investigate Ornstein-Uhlenbeck models and other appropriate mean-reversion models, but must not assume that a theoretical model accurately represents real market behaviour.

---

7. Data Requirements

The initial market-data provider is Twelve Data.

The research agent must investigate:

- Historical daily OHLCV.
- Adjusted historical prices where available.
- Intraday candles where available.
- Volume.
- Symbol and exchange metadata.
- Corporate actions.
- Dividends.
- Stock splits.

Use approximately 5–10 years of daily history where available.

The agent must check actual Twelve Data account entitlements before selecting the research universe.

For large historical studies, use batch requests where supported, cache responses and respect API quotas.

Data-quality requirements:

- No duplicate timestamps.
- No unexplained missing periods.
- Correct trading calendars.
- Consistent currencies.
- Correct split adjustments.
- No look-ahead bias.
- No survivorship bias.
- No accidental use of future corporate-action information.

The agent must document whether prices are adjusted or unadjusted and ensure that dividends and corporate actions are handled consistently.

---

8. Backtesting Requirements

The purpose of backtesting is to establish whether statistical arbitrage has historically demonstrated a robust, repeatable and economically viable edge.

Recommended historical testing period

Target 5–10 years of daily history where available.

Split the data chronologically:

- Training: approximately 60%.
- Validation: approximately 20%.
- Untouched out-of-sample test: approximately 20%.

Do not randomly shuffle time-series observations.

The agent must also implement walk-forward testing.

Example:

1. Estimate relationships using historical training data.
2. Test the following period.
3. Move the training window forward.
4. Re-estimate parameters.
5. Test the next unseen period.
6. Repeat.

The final test set must remain untouched until the research decisions are finalised.

Required experiments

Test:

- Different entry Z-scores.
- Different exit Z-scores.
- Different rolling windows.
- Different hedge-ratio methods.
- Different stop-loss rules.
- Different holding periods.
- Different universe sizes.
- Different volatility regimes.
- Different liquidity requirements.
- Different position-sizing methods.

The system must retain the results of unsuccessful experiments.

It must not hide failed strategies or report only the best configuration.

Avoiding Overfitting

The agent must investigate:

- Multiple hypothesis testing.
- False discoveries.
- Parameter sensitivity.
- Walk-forward validation.
- Out-of-sample performance.
- Survivorship bias.
- Look-ahead bias.
- Data snooping.
- Regime dependence.

A strategy that only works with one precise parameter combination should receive a robustness warning.

---

9. Realistic Execution and Costs

Every backtest must account for:

- Bid/ask spreads.
- Brokerage commissions.
- Slippage.
- Market impact.
- Short-selling availability.
- Borrow costs.
- Dividend payments on short positions.
- Partial fills.
- Execution delays.

The system must never assume unlimited liquidity.

Use historical bid/ask data where available.

If only OHLCV data exists, use conservative execution assumptions and explicitly label the results as approximate.

Do not claim that daily-candle backtesting proves intraday execution profitability.

---

10. Performance Measurements

Every experiment must calculate:

Profitability

- Total net profit.
- Net ROI.
- Annualised return.
- Average return per trade.
- Average reward-to-risk ratio.
- Profit factor.
- Profit per $100 invested.

Risk

- Maximum drawdown.
- Sharpe ratio.
- Sortino ratio.
- Volatility.
- Worst trade.
- Longest losing streak.
- Exposure.
- Tail risk.

Trading performance

- Number of trades.
- Win rate.
- Average holding period.
- Median holding period.
- Average winning trade.
- Average losing trade.
- Turnover.
- Capital utilisation.

Statistical performance

- Cointegration test statistics.
- ADF p-values.
- Spread half-life.
- Hedge-ratio stability.
- Out-of-sample performance.
- Parameter sensitivity.

All financial performance figures must be net of modelled costs.

---

11. Portfolio Construction

The agent must investigate:

- Equal-risk allocation.
- Volatility-adjusted sizing.
- Dollar-neutral portfolios.
- Beta-neutral portfolios.
- Sector exposure controls.
- Correlated position limits.
- Maximum simultaneous positions.
- Capital allocation across independent pairs.

Dollar neutrality does not necessarily mean market neutrality.

The system must report net market, sector and factor exposures.

---

12. Required Research Deliverables

The agent must produce:

1. A complete explanation of the statistical arbitrage approach.
2. A description of all tested mathematical models.
3. An automatically discovered candidate-pair database.
4. A record of every backtesting experiment.
5. A comparison of model configurations.
6. Equity curves.
7. Drawdown graphs.
8. Spread and Z-score graphs.
9. Rolling performance graphs.
10. Parameter sensitivity graphs.
11. Out-of-sample performance reports.
12. A list of failed and successful candidates.
13. A final profitability assessment.

Each result must be reproducible using saved configurations and data references.

---

13. Conditions for Passing Research

A candidate strategy must not be declared profitable simply because its historical total return is positive.

It must demonstrate:

- Positive net out-of-sample performance.
- Acceptable drawdown.
- Sufficient trade count.
- Reasonable statistical evidence.
- Robustness across multiple parameter settings.
- No dependence on look-ahead information.
- Acceptable execution-cost sensitivity.
- Stability across different market regimes.

If it fails these conditions, document the failure and investigate whether the model can be improved without overfitting.

---

14. Final Objective

The ultimate objective is to discover whether stock statistical arbitrage offers a measurable and repeatable opportunity after realistic trading costs.

The research agent must remain objective.

It must be willing to conclude that:

- A particular pair is unsuitable.
- A statistical relationship is unstable.
- A model is overfitted.
- Transaction costs eliminate the edge.
- A strategy is not sufficiently profitable.

Only validated strategies should progress to independent paper trading.

This document is the authoritative statistical arbitrage research rulebook. All experiments, reports and eventual implementations must remain consistent with it unless a documented and justified research revision is made.
