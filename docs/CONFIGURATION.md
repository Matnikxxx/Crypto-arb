# Configuration

| File | Purpose |
|---|---|
| `configs/platform.json` | All platform settings (below) |
| `configs/schema.json` | Validation rules: type, min, max, enum and min_items per dotted key, plus cross-field rules. Shared by Python (`core/config.py`) and the dashboard (`dashboard/validate.js`). |
| `configs/crypto_exchanges.json` | Connectivity: enabled exchanges, native WS support, timeouts and retries (see `docs/EXCHANGE_CONNECTIVITY.md`) |

There are no credential, API-key or live-trading settings, by design.

## Validate, inspect, override

```
python -m core.config validate
python -m core.config show --set statarb.z_entry=2.5 --set risk.max_open_positions=2
python -m backtest.run --strategy statarb ... --set statarb.allow_short=false
```

- Overrides are `dotted.key=value`, and values are parsed as JSON where possible.
- An unknown key, a wrong type, an out-of-range value or a broken cross rule fails before any work starts.
- Every report stores the config **fingerprint**, a hash of the effective config, so results can be traced to their settings.

Cross rules:
- `train_frac + val_frac < 1`, which leaves an untouched test set.
- `z_exit < z_entry < z_stop`.
- `halflife_min < halflife_max`.

## Sections of `platform.json`

| Section | Key settings |
|---|---|
| `universe` | `assets`; `quote_preference` (USDT, USD, USDC: one quote per portfolio, never mixed); `quote_by_exchange`; `exchanges` for xarb and paper trading |
| `history` | `exchanges`, `timeframes`, `days`, `max_requests_per_run`, `ohlcv_limit` per exchange |
| `storage` | `db_path`, `parquet_dir` |
| `fees` | `source_order` (override, then ccxt_market, then default); `default_taker_bps`; `overrides_taker_bps` per exchange. Set an override if you have a different fee tier. |
| `execution` | `slippage_buffer_bps` (xarb safety buffer per leg), `latency_ms`, `max_participation` (candle model), `max_book_wait_ms` |
| `risk` | See `docs/RISK_MANAGEMENT.md` |
| `xarb` | `mode` (prefunded or transfer); `min_net_edge_bps`; `max_notional_quote`; `inventory_split` (share of each exchange's capital held in base); `latency_vol_bps_per_sqrt_s`; `book_depth`; `transfer.*` (delay, withdrawal fee, risk z, volatility) |
| `statarb` | Discovery thresholds (`corr_min`, `fdr_alpha`, `adf_alpha`, `require_kpss`, half-life range, `beta_drift_max`, `max_pairs`, `max_pairs_per_asset`); model (`spread_type`, `hedge_method`, `lookback`); signals (`z_entry`, `z_exit`, `z_stop`, `max_hold_bars`); `allow_short`, `short_cost_bps_per_day`, `pair_notional_pct` |
| `research` | `search` (grid or random), `n_random`, `seed`, `train_frac`, `val_frac`, `wf_folds`, `min_trades`, `workers`, `statarb_grid`, `xarb_grid` |
| `backtest` | `capital`, `fee_multiplier`, `candle_slippage_bps`, `monte_carlo_runs` |
| `paper` | `capital`, `minutes` (≤ 340), `poll_s`, `snapshot_every_s`, `strategies`, `halt` |

## Capital and currency

- Default capital is 100 in the portfolio's quote currency, for example USDT on OKX or USD on Kraken.
- At 100 capital, exchange minimum order sizes and fixed costs bind. That is realistic and intended.
- Capital examples for 1,000 and 10,000 in reports scale linearly and are labelled as such.
