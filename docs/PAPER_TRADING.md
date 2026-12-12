# Paper trading (`paper/`)

```
python -m paper.engine --strategies xarb[,statarb] --minutes 30 --capital 100 \
    [--exchanges okx,kraken,coinbase --assets BTC,ETH --allow-unvalidated --reset --set risk.max_open_positions=2]
```

## What it is

- Simulated fills on **live public** order books.
- No real orders are placed and no credentials are used. Nothing in the code can switch to live trading (see `docs/ARCHITECTURE.md`, "Safety boundary").
- Each strategy runs in its own slot, with its own virtual balances, engine, `SimBroker` (book model) and `RiskManager`. These are the same classes as in backtests.

## What it is not

- It is not a 24/7 service.
- A run is bounded: `--minutes`, at most 340, which fits inside the 355-minute workflow timeout.
- The static dashboard shows the state saved at the end of a run (and every minute during it, in the job's workspace). It does **not** receive live data.

## Data

- `marketdata.live.LiveMarketData` uses native WS for binanceus, okx, kraken and coinbase, and bounded REST polling (`paper.poll_s`) elsewhere.
- Only books that are valid and fresh (≤ `risk.max_data_age_ms`) reach the strategies. Rejections are counted per exchange and reason in `results/paper/index.json` (`health`).
- statarb slots poll candles once a minute and act only on closed bars.

## Strategies

- **xarb.**
  - Equivalence groups are built from the reachable exchanges (same base, quote, spot, active).
  - The most common quote is kept, so currencies are never mixed.
  - The pre-funded inventory is sized from the first valid books.
- **statarb.**
  - Uses only a research strategy whose verdict starts with `PASS`.
  - Without one, the slot is not created and a note explains why.
  - `--allow-unvalidated` uses the best-ranked research strategy anyway. It is labelled `validated: false` everywhere.
  - Warm-up comes from recent candles. No trading happens during warm-up.

## Persistence across runs

- Each slot saves `results/paper/<strategy>/state.json`. The file holds balances, open positions, pending orders, trades, rejections, risk state, equity history, metrics and recent opportunities.
- In Actions, `results/` lives on the `platform-results` branch.
- The next run restores the account and continues it. `--reset` starts fresh.

## Stopping

1. The runtime is reached (normal end).
2. **Cancel the workflow run.** The runner sends SIGINT, then SIGTERM. The engine catches them, stops the feed and saves state. The final step (`if: always()`) records status and pushes results. GitHub force-kills processes that ignore the signals after a short grace period. The last periodic save (at most 1 minute old) is the fallback, and it is only kept if the final step manages to push.
3. **Commit `results/paper/STOP`** to the `platform-results` branch. The next run stops at its first tick. A running job does not see the file, because it pulled results only at start.
4. **Set `paper.halt=true`** with `--set paper.halt=true` or the workflow `set` input. The risk manager starts halted: no new positions are opened, and exits are still allowed.
5. **Risk halt.** Max drawdown or daily loss. Exits stay allowed.

## Results

`results/paper/index.json` holds the run summary, notes, stop reason and data health. The dashboard's Paper trading page shows, per slot:
- equity
- realised and unrealised PnL
- positions
- trades
- rejected orders
- risk events
- opportunities
