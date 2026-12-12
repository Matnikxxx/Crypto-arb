# GitHub Actions

Every workflow except Tests is **manual** (`workflow_dispatch`). No workflow is scheduled, and none runs 24/7. Each has a timeout. None uses a secret other than the automatic `GITHUB_TOKEN`. A test checks all of this.

| # | Workflow | File | What it does | Timeout |
|---|---|---|---|---|
| 1 | Exchange connectivity | `crypto-connectivity.yml` | Public REST and WS test of every enabled exchange. Writes `results/connectivity` and the run summary. | 15 min |
| 2 | Historical data collection | `collect-history.yml` | Incremental OHLCV collection into `data/market.sqlite`, coverage report. Optional order-book capture (`record_books_minutes`) and Parquet export. | 120 min |
| 3 | Strategy research | `research.yml` | `research.run` for statarb, xarb or both | 180 min |
| 4 | Backtest | `backtest.yml` | One `backtest.run` | 90 min |
| 5 | Paper trading | `paper-trading.yml` | Bounded paper session (`minutes` ≤ 340), continuing saved accounts | 355 min |
| 6 | Reports and dashboard | `reports.yml` | Builds the static site and `REPORT.md`, uploads the `dashboard-site` artifact, optional Pages deploy | 15 min |
| - | Tests | `tests.yml` | Config validation and the test suite, on push, pull request and manual run. No network needed. | 20 min |

Run order: 1, then 2 (with `record_books_minutes > 0` for xarb), then 3, 4, 5, then 6.

From a terminal:

```
gh workflow run collect-history.yml -f exchanges=okx,kraken -f timeframes=1h -f days=365 -f record_books_minutes=20
gh workflow run research.yml -f family=statarb -f exchange=okx -f timeframe=1h
gh workflow run backtest.yml -f strategy=statarb -f exchange=okx -f pair=ETH/USDT,BTC/USDT
gh workflow run paper-trading.yml -f strategies=xarb -f minutes=30
gh workflow run reports.yml
```

Inputs are passed to scripts through environment variables, never interpolated into shell code. `set` inputs take space-separated `key=value` config overrides, which are validated before any work starts.

## Where results go

- **Small results (JSON).** Committed to the `platform-results` branch by `scripts/results_branch.sh push`. The script pushes only the files the job changed since its pull, merges `status.json` and every `index.json` with the branch copy, and retries on concurrent pushes. Jobs that run at the same time therefore never drop or revert each other's results. Every job pulls this branch first, so results accumulate across runs. Job status (`results/status.json`) is updated at start and at end (`if: always()`).
- **Market database.** `data/market.sqlite` is carried between runs by `actions/cache`. It is not committed. Each collection run saves a new cache entry, and research and backtest restore the newest one. Cache entries unused for 7 days are evicted, and the repository cache limit is 10 GB. If the cache is gone, run collection again.
- **Artifacts.** Every run uploads its outputs, kept for 30 days. Raw market data is uploaded only by the collection run when Parquet export is on.

## Limits you should know

- **A workflow is not a server.** A job runs on a fresh VM, does its work and exits. Paper trading is a series of bounded sessions, not a continuous process. A hosted job can run for at most 6 hours.
- **Stopping a job.** "Cancel workflow" asks the runner to stop:
  - The running process receives SIGINT, then SIGTERM. The paper engine catches these and saves state.
  - After a short grace period, the runner force-kills whatever is still running.
  - `if: always()` steps (status and results push) still run after cancellation. They can be skipped if the runner itself is lost, for example after a hosted-runner outage or a timeout during that step.
  - A step that is in the middle of a network call may not stop instantly.
  - Cancellation is not guaranteed to be immediate.
  - Mid-run, a cancelled paper session loses at most the time since the last periodic save, about 1 minute.
- **Runner location.** GitHub-hosted runners run in US data centres. Binance returns HTTP 451 and Bybit returns a CloudFront 403 from them, so both are reported as `restricted` and skipped. Running locally from an allowed location, or using a self-hosted runner there, would change that. Neither is set up here.
- **Free-tier minutes.** Private repositories have a monthly minutes quota on the free plan. A 340-minute paper run uses 340 of them.
- **Pages.** See `docs/DASHBOARD.md`.
- **Unused secret.** The old `TWELVE_DATA_API_KEY` repository secret is not used by any workflow and can be deleted.
