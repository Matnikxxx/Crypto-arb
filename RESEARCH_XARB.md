# Cross-Exchange Stock Arbitrage — Study Notes, Design and Status

Research/paper only. Section numbers refer to the cross-exchange rulebook.

## 1. Digest of the rulebook
- A price gap is not an arbitrage: it must be **equivalent instrument + timestamp-aligned FX + executable bid/ask + depth-consumed VWAP + all per-venue costs**, and both legs must be simulated.
- Equivalence comes from identifiers (ISIN, issuer, ADR ratio, source), **never from names** (§5). Related-but-not-identical = relative value (Class C), not arbitrage.
- Free daily candles cannot establish executability (venues close at different UTC times). Without timestamped quotes + depth the only honest verdict is **UNVERIFIED** (§6, §12).
- Pre-funded pools or borrow/transfer costs must be modelled; legs are not simultaneous (§4).

## 2. Code map
| Rulebook | Code |
|---|---|
| §5 registry, relationship classes 1–5, strict eligibility | `xarb/instruments.py` |
| §3.1 timestamp-aligned FX, sessions (tz/DST), §3.4 book consumption, per-venue fees/taxes | `xarb/market.py` |
| §3.2 `P_eq = (R_A/R_B)·P_B·FX` (ADR example $20 tested) | `engine.Market` |
| §3.3 gross/net spread, §4 two-leg sim (parallel/buy_first/sell_first, delays, partial fills, rejects, closed venue, residual unwind, stuck penalty), pre-funded pools & rebalance, simultaneous mode with borrow/transfer | `xarb/engine.py` |
| §10 classes A–D with reasons | `engine.run` |
| §8 metrics, §7 splits/grid/log/test lock, §12 gates (PASS/FAIL/UNVERIFIED), daily preliminary path | `xarb/analysis.py` |
| §11 coverage report | `xarb/coverage.py` |
| Ground truth | `xarb/synthetic.py`, `tests/test_xarb.py` |

Run: `python run_xarb.py [--null|--top-only|--source twelvedata]`; tests: `pytest tests`.

## 3. Status — honest
- **No real-market result.** Twelve Data host is blocked here and no key exists; entitlements/exchange coverage were not checked. With a key, `--source twelvedata` writes a coverage report and an UNVERIFIED verdict: Twelve Data daily candles give no venue bid/ask or depth.
- Synthetic validation (machinery only; `results_xarb/`):
  - planted mispricings, full depth → **FAIL** (net positive but both-leg completion 56 %, residual exposure, only 33 % of validation grid profitable);
  - null universe → **FAIL**, zero profit;
  - top-of-book only → **UNVERIFIED** (never Class A);
  - unverified mapping → all Class D; daily candles → Class D (`trading_hour_mismatch`).
- Findings from the sim: stale-quote "opportunities" dominate detections and lose after a ≥1-bar delay; UK stamp duty (50 bps assumed) kills the buy-London direction; profit needs fast legs and real mispricing.

## 4. Limitations / not done
- 10 s bars: minimum delay 1 bar; sub-second competition not representable. No holiday calendars. Rebalancing is instant (cost only; no settlement lag). Tax rates and fees are assumptions.
- Only one pair type exercised (dual-listed). ADR ratio math is unit-tested but not run through the full pipeline; same-venue (§2.1) consolidated-vs-venue data is not modelled.
- Currency exposure is a constant approximation; settlement exposure not computed.
