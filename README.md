# Crypto-arb: stock-arbitrage research (paper/research only)

No live trading, no orders, no brokerage. Two **independent** pipelines, each governed by its authoritative spec in `strategies/`:

| Pipeline | Spec | Code | Data | Collection config |
|---|---|---|---|---|
| A. Statistical arbitrage / pairs | `strategies/STATISTICAL_ARBITRAGE_STRATEGY.md` | `statarb/`, `run_research.py` | `data/statarb/` | `configs/statarb_collection.json` |
| B. Cross-exchange arbitrage | `strategies/CROSS_EXCHANGE_ARBITRAGE_STRATEGY.md` | `xarb/`, `run_xarb.py` | `data/xarb/` | `configs/xarb_collection.json` |

Shared infrastructure: `marketdata/` (provider-agnostic; Twelve Data is the first provider). Read the specs and `strategies/*_RESEARCH_NOTES.md` before changing a strategy.

## Twelve Data setup
1. Get a free (Basic) key. **Never commit it.**
2. Local: `cp .env.example .env`, put the key after `TWELVE_DATA_API_KEY=`, then `set -a; source .env; set +a`. (`.env` is git-ignored.)
3. GitHub: repository secret `TWELVE_DATA_API_KEY` (already added). The coding agent does **not** get Actions secrets; only the collection workflow does.
4. `pip install -r requirements.txt`

The client sends the key as `Authorization: apikey <key>` (never in the URL), redacts it from all errors, and never logs it.

## Collect data (independent of backtesting)
```bash
python -m marketdata.collect --strategy statarb --dry-run   # plan + credit estimate; no key, no network
python -m marketdata.collect --strategy statarb             # download (verify -> download -> quality report)
python -m marketdata.collect --strategy xarb                # daily candles + capability probe + data-gap report
# options: --refresh (re-fetch even if fresh)  --daily-budget N (default 700, hard cap 800)
```
Output per strategy under `data/<strategy>/`: `daily/` and `intraday/` CSVs with a `.meta.json` provenance sidecar (provider, symbol, MIC, interval, adjust mode, retrieval time, request params without credentials, row count, first/last, sha256, quality results), `availability.json`, `reports/` (`collection_summary.json`, `quality.md`, and for xarb `data_gaps.md`, `capabilities.json`). Quota ledger: `data/_meta/usage.json` (account-wide, shared).

Behaviour: symbols are probed (1 credit each, negative results cached) before download; fresh cache means zero calls; stale data is fetched incrementally with a 14-day overlap; if overlapping closes changed (split/dividend back-adjustment) the full history is re-downloaded so adjusted prices stay consistent; daily budget exhaustion defers remaining jobs (reported, never exceeded); 429 → exponential backoff, daily-limit 429 → stop. **Missing candles are reported, never filled.**

Exit codes: `0` ok (deferred/unavailable are reported in the summary), `1` job failures (network/other), `2` key missing, `3` auth failed.

## GitHub Actions
- `collect-market-data.yml` — **manual only** (`workflow_dispatch`): choose strategy, dry-run (default **on**), refresh, budget. The secret is exposed to a single step (`Collect`) as an env var. Data is uploaded as an artifact (30 days) and committed to the `market-data` branch by a separate `persist` job that has no access to the key. Previous data (and the quota ledger) are restored from that branch, avoiding duplicate downloads.
- `research.yml` — manual, no secret: runs a strategy on the stored data.
- `tests.yml` — pytest on PR/push, no secret, mocked HTTP only.
Nothing is scheduled; no paid services.

## Run research
`python run_research.py --source synthetic|local` (stat-arb), `python run_xarb.py [--null|--top-only|--source twelvedata]` (cross-exchange; the last reads stored data and is always UNVERIFIED without bid/ask+depth). Tests: `python -m pytest -q tests`.

## Known Twelve Data Basic-plan limits
- 8 credits/minute, 800/day; **1 credit per symbol per request** (batching does not save credits). One intraday page = 5000 bars = 1 credit; 5min ≈ 64 sessions per page, so deep intraday history costs many credits and may be capped by the plan.
- Free plan is essentially US equities/forex; non-US venues (LSE etc.) typically return a plan error. This is probed and recorded, never assumed.
- **No bid/ask, no order-book depth** on REST: `/quote` gives last/OHLC and exchange timestamp only. Cross-exchange results therefore stay **data-limited / UNVERIFIED**; nothing is invented.
- Corporate-action endpoints (`/splits`, `/dividends`) may be plan-restricted; adjustment is requested via `adjust=all` (back-adjusted).
- Response shapes were implemented from the public API docs and are exercised only with mocked HTTP in this repo; the live API has not been called from this sandbox (host blocked).
