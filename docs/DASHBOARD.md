# Dashboard (`dashboard/`)

The dashboard is a static, responsive site built from vanilla HTML, CSS and JS. It has no build step, no framework and no CDN.

```
python -m reporting.build --results results --out site
python -m http.server -d site 8000        # open http://localhost:8000
```

`reporting.build` copies `dashboard/` and every results JSON into `site/data/`. It also writes `site/data/manifest.json` and `results/REPORT.md`, and copies `configs/` into `site/data/config/`.

## It is a snapshot, not a live feed

- The site shows whatever results existed when it was built. Every page shows the build time and each result's age.
- It does not connect to exchanges.
- It does not receive live data.
- It cannot start or stop workflows. Where a page offers an action, it generates a `gh workflow run ...` command to paste.

## Pages

| Page | Shows |
|---|---|
| Overview | Job status (connectivity, history, research, backtest, paper), data coverage, latest verdicts, notes |
| Exchanges | Connectivity per exchange (REST steps with latency, WS result), restrictions with the error detail |
| Arbitrage | Recent xarb opportunities from paper trading and backtests: class, gross and net bps, cost breakdown, rejection reasons. Indicative candle divergence is labelled as such. |
| Research | Research runs with verdict; detail with splits, discovery funnel, rejection reasons, experiments, walk-forward, gates, sensitivity, regimes |
| Backtests | Run list; detail with equity and drawdown charts, metrics, trades, failed orders, Monte Carlo, assumptions; comparison chart on an elapsed-% axis; run form that generates a `gh workflow run backtest.yml` command |
| Paper trading | Per slot: equity curve, realised and unrealised PnL, balances, open positions, trades, rejections, risk events, data health |
| Configuration | `platform.json` viewer and an override editor. Overrides are validated in the browser by `validate.js`, a port of `core.config` that tests keep in sync. The editor outputs `--set` arguments. |

## Accessibility and design

- **Text.** All untrusted values are inserted with `textContent`, never as HTML.
- **Status.** Status is always shown with an icon and a text label, never with colour alone.
- **Charts.**
  - Line charts have a crosshair and tooltip, and a legend when there are two or more series.
  - Series colours come from a CVD-validated palette in fixed order.
  - Tables carry the underlying numbers.
- **Themes.** Light and dark themes follow the system setting, with a manual toggle.
- **Layout.** The layout is usable down to phone width; tables scroll horizontally.

## Hosting

- **Default.** The `site` artifact of the "6. Reports and dashboard" workflow. Download and unzip it, then serve it locally as shown above.
- **GitHub Pages.** Set the workflow input `deploy_pages=true` and enable Pages with the source "GitHub Actions". Pages on a **private** repository needs a paid GitHub plan; on a free plan it only works if the repository is public. A Pages site is public: it would expose the research results, though never any secrets.
