CROSS-EXCHANGE STOCK ARBITRAGE — RESEARCH, MARKET STRUCTURE AND BACKTESTING RULEBOOK

Purpose: This document defines the research framework for identifying and testing price discrepancies involving equivalent or economically comparable securities trading across different stock exchanges and markets.

Status: Research and validation only. No live trading.

---

1. What is Cross-Exchange Arbitrage?

Cross-exchange arbitrage attempts to exploit price differences for the same security, or securities representing equivalent economic ownership, across different exchanges or trading venues.

Unlike statistical arbitrage, which searches for statistical relationships and expected mean reversion, cross-exchange arbitrage focuses on identifying price discrepancies that may be caused by differences in:

- Trading venues.
- Market liquidity.
- Order-book supply and demand.
- Trading hours.
- Currency conversion.
- Market access.
- Temporary pricing inefficiencies.

The basic concept is:

1. Identify equivalent securities trading in different markets.
2. Collect comparable market prices.
3. Convert prices into a common currency.
4. Account for share ratios and instrument differences.
5. Calculate executable buy and sell prices.
6. Deduct transaction and execution costs.
7. Determine whether a profitable opportunity exists.
8. Simulate both sides of the trade.

A price discrepancy is not automatically an arbitrage opportunity.

The difference must be sufficiently large, executable and economically valid after all costs.

---

2. Different Types of Stock Cross-Exchange Arbitrage

The agent must distinguish between the following market structures.

2.1 Same-Security Cross-Venue Arbitrage

The same fungible stock is available through multiple trading venues.

For example, a US-listed stock may be traded across different exchanges and alternative trading systems.

The agent investigates whether executable bid and ask prices differ sufficiently across venues.

Important:

NYSE and Nasdaq listings are not necessarily different securities. A security can trade across multiple venues.

Price differences are often extremely short-lived and may be captured by professional market participants using faster market-data and execution infrastructure.

A free historical end-of-day dataset cannot establish that such opportunities were executable.

The agent must distinguish:

- Exchange-specific prices.
- Consolidated market prices.
- Broker-routed executions.
- Market-maker quotes.
- Alternative trading systems.

2.2 Dual-Listed Company Arbitrage

Some companies have securities listed on more than one stock exchange.

The same underlying economic ownership may be represented by shares trading in different currencies and markets.

Example research candidates include companies with listings in London and other international markets.

The system must verify:

- That the securities represent equivalent ownership.
- Whether share classes differ.
- Whether conversion or fungibility restrictions exist.
- Whether transfer between markets is possible.
- Whether settlement systems differ.
- Whether market hours overlap.

Do not assume that two securities with the same company name are interchangeable.

2.3 ADR Arbitrage

American Depositary Receipts (ADRs) represent ownership interests in foreign companies through depositary arrangements.

An ADR may represent one underlying share, multiple underlying shares or a fraction of an underlying share.

The relationship must be adjusted using the correct ADR ratio.

Example:

Suppose:

- An underlying foreign share trades at 100 units of local currency.
- The exchange rate is 10 local currency units per USD.
- One ADR represents two underlying shares.

The theoretical ADR value is:

(2 × 100) / 10 = $20.

If the ADR trades at $20.40, the theoretical discrepancy is $0.40 before costs.

The system must investigate whether that discrepancy is genuinely exploitable.

It must account for:

- ADR ratios.
- Currency conversion.
- Depositary fees.
- Taxes.
- Trading restrictions.
- Conversion and cancellation costs.
- Settlement.
- Foreign-market liquidity.
- Trading-hour differences.

2.4 Related-Security Cross-Market Arbitrage

Sometimes securities are not identical but have a close economic relationship.

Examples include:

- A company's ordinary shares and related depositary receipts.
- Different share classes.
- Certain cross-listed securities.
- Closely linked listed instruments.

This is not automatically risk-free arbitrage.

The agent must classify these opportunities as relative-value or convergence trades when economic equivalence cannot be established.

They must not be reported as guaranteed arbitrage.

---

3. Mathematical Foundations

3.1 Currency Normalisation

All compared prices must be converted into a common base currency.

For example:

- Market A price: 100 GBP.
- Market B price: 125 USD.
- GBP/USD: 1.25.

Market A's USD-equivalent price:

100 × 1.25 = $125.

The system must use timestamp-aligned exchange rates.

It must not compare prices using an outdated currency conversion rate.

3.2 Instrument Conversion Ratio

Some instruments represent different quantities of the same underlying economic asset.

Define:

R = number of underlying shares represented by one equivalent instrument.

Theoretical equivalent price:

P_equivalent = R × P_underlying × FX_conversion

The exact formula depends on the direction of conversion and the instrument's contractual structure.

The agent must verify the conversion ratio using authoritative instrument metadata.

3.3 Executable Prices

The system must compare actual executable prices rather than last-traded prices.

For a potential buy on Exchange A and sell on Exchange B:

Gross spread = Sell Bid(B) - Buy Ask(A)

Gross percentage spread:

[(Sell Bid(B) - Buy Ask(A)) / Buy Ask(A)] × 100

Net opportunity:

Net Profit = Executable Sell Proceeds - Executable Buy Cost - All Costs

All Costs must include applicable:

- Exchange fees.
- Brokerage commissions.
- Bid/ask spread effects.
- Currency conversion costs.
- Taxes.
- Depositary fees.
- Transfer costs.
- Borrow costs if short-selling is required.
- Market impact.
- Execution slippage.

The agent must model fees separately for each market.

3.4 Order-Book Depth

A displayed price is not necessarily available for the desired trade quantity.

The system must inspect the order book and calculate the volume-weighted execution price.

For example:

Venue| Ask| Available quantity
Exchange A| $100.00| 50
Exchange A| $100.10| 100
Exchange B bid| $100.50| 30
Exchange B bid| $100.40| 100

A trade for 100 shares cannot assume that all 100 shares can be bought for $100.00 or sold for $100.50.

The simulator must consume available order-book levels and calculate actual volume-weighted prices.

Where full depth is unavailable, it must use conservative assumptions and mark the result as an estimate.

---

4. Trading Logic

The agent must investigate two execution approaches.

4.1 Simultaneous Buy and Sell

The strategy identifies:

- A relatively cheaper venue.
- A relatively more expensive venue.

It simulates buying the security on the cheaper venue and selling an equivalent quantity on the more expensive venue.

Both legs should be coordinated.

The system must model:

- Different execution speeds.
- Partial fills.
- Unfilled orders.
- Price changes between legs.
- Order cancellation.
- Residual exposure.

The two legs must not be assumed to execute simultaneously simply because they were submitted at the same time.

4.2 Pre-Funded Cross-Market Execution

When securities cannot be transferred immediately between markets, the system must model separate capital pools.

For example:

- USD capital allocated to the US venue.
- GBP capital allocated to the UK venue.

The system must not assume that cash or securities can move instantly between exchanges.

If a strategy requires short selling, it must model borrowing availability and associated costs.

The system should investigate whether pre-positioned securities and cash are required for each market.

---

5. Instrument Discovery

The agent must create an instrument-equivalence registry.

Each candidate should include:

- Company name.
- Instrument name.
- Ticker.
- Exchange.
- Market identifier.
- Currency.
- ISIN where available.
- Instrument type.
- Share class.
- ADR ratio if applicable.
- Underlying security.
- Trading hours.
- Settlement information.
- Conversion restrictions.
- Data source.

The registry must classify each relationship:

1. Identical fungible security.
2. Dual-listed equivalent security.
3. ADR and underlying share.
4. Related but non-identical securities.
5. Unverified relationship.

Only verified economically equivalent securities may qualify for strict cross-exchange arbitrage.

Related but non-identical securities must be reported separately as relative-value opportunities.

The agent must never automatically match securities solely because their company names are similar.

---

6. Data Requirements

The initial provider is Twelve Data.

The research agent must investigate availability of:

- Historical OHLCV.
- Real-time prices.
- Bid and ask.
- Exchange metadata.
- Trading calendars.
- Currency conversion data.
- Historical exchange rates.
- Corporate actions.
- ADR and underlying instrument metadata.

The system must check actual subscription entitlements and supported exchanges.

Critical data limitation

Historical daily candles are useful for identifying broad pricing relationships, but they cannot reliably establish executable cross-exchange arbitrage.

For serious intraday research, the system needs timestamped bid/ask quotes and ideally order-book depth from the relevant venues.

Twelve Data's free Basic plan has limited market coverage, API credits and WebSocket symbol access. The agent must not assume that a free feed provides consolidated real-time quotes from every exchange.

When exchange-specific quotes or depth are unavailable:

- Mark the relevant experiment as data-limited.
- Do not invent order-book information.
- Do not claim verified execution profitability.
- Identify the additional data needed.

---

7. Backtesting Framework

The objective is to determine whether cross-exchange pricing discrepancies are sufficiently frequent, large and executable to generate positive net returns.

Historical research period

Start with 3–5 years of historical data where available.

For daily data, examine long-term price relationships and broad historical discrepancies.

For intraday arbitrage, use sufficiently granular timestamped quote data.

The agent must not treat daily high and low prices as simultaneous executable opportunities.

Testing stages

Stage 1: Instrument validation

- Verify instrument equivalence.
- Confirm currencies.
- Verify conversion ratios.
- Verify market trading calendars.

Stage 2: Price discrepancy discovery

- Calculate equivalent prices.
- Calculate gross spreads.
- Measure discrepancy frequency.
- Measure discrepancy duration.
- Identify which venue is cheaper.

Stage 3: Cost modelling

- Add commissions.
- Add exchange fees.
- Add currency conversion.
- Add execution slippage.
- Add transfer and settlement costs where applicable.

Stage 4: Execution simulation

- Simulate both legs.
- Model partial fills.
- Model order-book consumption.
- Model execution delays.
- Model capital requirements.
- Measure unhedged exposure.

Stage 5: Out-of-sample validation

- Test on unseen historical periods.
- Evaluate different market regimes.
- Repeat with different trade sizes.
- Test sensitivity to transaction costs.

Recommended backtesting duration

Use as much high-quality timestamped data as is realistically available.

Three to five years is a useful research target, but data quality and quote granularity are more important than simply increasing the number of historical years.

If only daily historical prices are available, the agent must classify the results as preliminary price-discrepancy research rather than a proven executable arbitrage backtest.

---

8. Required Performance Metrics

Profitability

- Total gross profit.
- Total net profit.
- Net ROI.
- Annualised return.
- Average profit per opportunity.
- Profit per $100 invested.
- Profit factor.
- Average net spread.

Opportunity quality

- Number of detected discrepancies.
- Number of executable opportunities.
- Average discrepancy size.
- Median discrepancy duration.
- Percentage remaining profitable after fees.
- Opportunity frequency by market session.

Execution quality

- Buy-leg fill rate.
- Sell-leg fill rate.
- Both-leg completion rate.
- Partial-fill rate.
- Average slippage.
- Average execution delay.
- Unhedged exposure.
- Failed execution rate.

Risk

- Maximum drawdown.
- Sharpe ratio.
- Worst execution.
- Maximum capital requirement.
- Currency exposure.
- Settlement exposure.
- Residual position risk.

All profitability calculations must be net of realistic costs.

---

9. Required Experiments

The agent must test:

- Different equivalent-security combinations.
- Different exchange combinations.
- Different trade sizes.
- Different liquidity requirements.
- Different market sessions.
- Different quote freshness limits.
- Different execution delays.
- Different fee structures.
- Different currency conversion assumptions.
- Different slippage assumptions.
- Different order-book consumption models.

It must also conduct adverse-condition testing.

Examples:

- One leg fills and the other does not.
- Prices move against the second leg.
- The market closes on one exchange.
- Currency rates move during execution.
- Available liquidity disappears.
- The security becomes temporarily restricted.

The agent must retain unsuccessful experiments.

---

10. Strategy Classification

Every detected opportunity must receive one of the following classifications.

Class A: Verified executable arbitrage

- Economically equivalent securities.
- Valid timestamped prices.
- Sufficient order-book depth.
- Positive net spread after all modelled costs.
- Feasible execution and settlement assumptions.

Class B: Potential arbitrage

- Equivalent instruments.
- Apparent positive net spread.
- Missing or incomplete execution information.

Class C: Relative-value opportunity

- Related securities.
- Economic relationship exists.
- No guarantee of direct conversion or equivalent ownership.

Class D: Invalid opportunity

- Incorrect instrument mapping.
- Stale prices.
- Unreliable currency conversion.
- Negative net profitability.
- Insufficient liquidity.

Only Class A opportunities may be described as verified executable arbitrage within the limits of the tested simulation.

Even Class A results are simulated evidence, not a guarantee of live execution.

---

11. Required Research Deliverables

The research agent must create:

1. A verified instrument-equivalence registry.
2. An exchange coverage report.
3. A market-data quality report.
4. A historical discrepancy database.
5. A list of all detected opportunities.
6. A list of opportunities remaining profitable after costs.
7. Execution simulation reports.
8. Net profitability comparisons.
9. Equity curves.
10. Spread-distribution graphs.
11. Opportunity-duration graphs.
12. Order-book depth visualisations where data exists.
13. Execution failure reports.
14. Currency-adjusted comparison graphs.
15. Out-of-sample results.
16. A final strategy viability assessment.

Each experiment must have a reproducible configuration and record of its data sources.

---

12. Conditions for Passing Research

A strategy must not pass simply because historical prices show discrepancies.

It must demonstrate:

- Correct instrument equivalence.
- Sufficient timestamp accuracy.
- Realistic executable pricing.
- Positive net profitability.
- Sufficient liquidity.
- Acceptable partial-fill and unhedged exposure risk.
- Feasible capital requirements.
- Reasonable sensitivity to costs and execution delays.
- Out-of-sample consistency.

If the free data available is insufficient to establish these conditions, the correct conclusion is that the strategy remains unverified.

The agent must not invent missing market information or present theoretical spreads as realised profits.

---

13. Final Objective

Determine whether cross-exchange stock arbitrage offers repeatable, economically viable opportunities after realistic costs and execution constraints.

The research agent must distinguish genuine executable arbitrage from:

- Apparent price differences.
- Currency-adjustment errors.
- Stale market data.
- Unrelated securities.
- Trading-hour mismatches.
- Illiquid securities.
- Theoretical opportunities that cannot be executed.

Only validated strategies should progress to independent paper trading.

This document is the authoritative cross-exchange arbitrage research rulebook. All research, experiments, reports and eventual implementations must remain consistent with it unless a documented and justified research revision is made.
