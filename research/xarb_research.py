"""Cross-exchange arbitrage research. Two evidence levels, never mixed:
  executable (recorded order books): parameter search on the first part of the recording, then ONE run on the
    held-out remainder, all through the event engine with book-walk fills, fees, latency and pre-funded inventory.
  indicative (stored candles): close-to-close divergence between exchanges for the same base AND quote. Closes are
    not simultaneous executable prices, so this can only say how often a gap larger than round-trip costs appeared;
    it is labelled non-executable and can never make a strategy pass.
Methodology follows strategies/CROSS_EXCHANGE_ARBITRAGE_STRATEGY.md (equivalence, executable prices, all costs,
two-leg simulation, A-D classes, out-of-sample), adapted from stocks to crypto spot."""
from __future__ import annotations

import itertools

import pandas as pd

from backtest.run import run_xarb
from cryptoconn.symbols import canon_asset
from marketdata.store import Store
from marketdata.universe import taker_fee_bps


def executable(cfg, store: Store, assets=None, capital=None, split=0.6) -> dict:
    st = store.snapshot_stats()
    if st.empty:
        return {"status": "no_data", "detail": "no recorded order books; run the capture or paper workflow to record some"}
    t0, t1 = int(st.first_ts.min()), int(st.last_ts.max())
    cut = int(t0 + (t1 - t0) * split)
    grid = cfg["research"]["xarb_grid"]
    keys = sorted(grid)
    evals = []
    for vals in itertools.product(*(grid[k] for k in keys)):
        p = dict(zip(keys, vals))
        lat = p.pop("latency_ms", None)
        r = run_xarb(store, cfg, assets, t0, cut, p, capital, latency_ms=lat, light=True)
        if r.get("status") == "no_data":
            return r
        m = r["metrics"]
        evals.append({"params": {**p, "latency_ms": lat}, "trades": m.get("trades"), "arb_net_pnl": m.get("arb_net_pnl"),
                      "roi": m.get("roi"), "fees": m.get("fees"), "classes": r["scan"]["classes"], "leg_mismatches": r["scan"]["leg_mismatches"]})
    elig = [e for e in evals if (e["trades"] or 0) >= 1 and (e["arb_net_pnl"] or 0) > 0]
    # prefer configs that are profitable with the HIGHER latency assumption (robust to slower execution)
    elig.sort(key=lambda e: (e["params"]["latency_ms"] or 0, e["arb_net_pnl"]), reverse=True)
    out = {"status": "ok", "recorded_span": [t0, t1], "selection_until": cut, "experiments": evals}
    if not elig:
        out["verdict"] = "FAIL: no configuration produced positive arbitrage PnL after costs on the selection window"
        return out
    best = elig[0]
    p = {k: v for k, v in best["params"].items() if k != "latency_ms"}
    test = run_xarb(store, cfg, assets, cut, t1 + 1, p, capital, latency_ms=best["params"]["latency_ms"])
    sens = {f"fee_x{fm}": run_xarb(store, cfg, assets, cut, t1 + 1, p, capital, fee_mult=fm, latency_ms=best["params"]["latency_ms"],
                                   light=True)["metrics"].get("arb_net_pnl") for fm in (1.5, 2.0)}
    sens["latency_x2"] = run_xarb(store, cfg, assets, cut, t1 + 1, p, capital, latency_ms=2 * (best["params"]["latency_ms"] or 500),
                                  light=True)["metrics"].get("arb_net_pnl")
    tm = test["metrics"]
    g = {"positive_arb_pnl_holdout": (tm.get("arb_net_pnl") or 0) > 0, "trades_holdout": (tm.get("trades") or 0) >= 5,
         "cost_sensitivity": (sens.get("fee_x2.0") or -1) > 0, "latency_sensitivity": (sens.get("latency_x2") or -1) > 0,
         "acceptable_drawdown": abs(tm.get("max_drawdown") or 0) <= cfg["risk"]["max_drawdown_pct"],
         "recording_long_enough": (t1 - t0) >= 6 * 3_600_000}
    failed = [k for k, v in g.items() if not v]
    test.update(name=f"xarb prefunded edge>={p.get('min_net_edge_bps')}bps size<={p.get('max_notional_quote')} latency {best['params']['latency_ms']}ms",
                sensitivity_arb_pnl=sens, gates=g, verdict="PASS (paper-trading candidate; simulated evidence)" if not failed else "FAIL: " + ", ".join(failed))
    out["strategies"] = [test]
    out["verdict"] = test["verdict"]
    return out


def indicative(cfg, store: Store, timeframe="1h", assets=None) -> dict:
    """Close-to-close cross-exchange divergence on stored candles (non-executable, labelled)."""
    s = store.series()
    s = s[s.timeframe == timeframe]
    groups = {}
    for r in s.itertuples():
        mk = store.market(r.exchange, r.symbol)
        if not mk:
            continue
        k = (canon_asset(mk["base"]), canon_asset(mk["quote"]))
        if assets and k[0] not in {canon_asset(a) for a in assets}:
            continue
        groups.setdefault(k, []).append((r.exchange, r.symbol, mk))
    rows = []
    for (b, q), venues in groups.items():
        if len(venues) < 2:
            continue
        closes = {ex: store.candles(ex, sym, timeframe)["close"] for ex, sym, _ in venues}
        fee = {ex: taker_fee_bps(ex, mk, cfg["fees"])[0] for ex, _, mk in venues}
        for (ea, _, _), (eb, _, _) in itertools.combinations(venues, 2):
            j = pd.concat([closes[ea], closes[eb]], axis=1, keys=[ea, eb]).dropna()
            if len(j) < 50:
                continue
            gap = (j[eb] / j[ea] - 1) * 1e4
            cost = fee[ea] + fee[eb] + 2 * cfg["execution"]["slippage_buffer_bps"]
            over = gap.abs() > cost
            runs = over.astype(int).groupby((~over).cumsum()).sum()
            rows.append({"instrument": f"{b}/{q}", "exchange_a": ea, "exchange_b": eb, "bars": int(len(j)),
                         "median_abs_gap_bps": float(gap.abs().median()), "p95_abs_gap_bps": float(gap.abs().quantile(0.95)),
                         "max_abs_gap_bps": float(gap.abs().max()), "round_trip_cost_bps": cost,
                         "frac_bars_gap_exceeds_cost": float(over.mean()), "longest_run_bars": int(runs.max()) if len(runs) else 0,
                         "mean_gap_bps": float(gap.mean())})
    return {"status": "ok" if rows else "no_data", "timeframe": timeframe, "pairs": sorted(rows, key=lambda r: -r["frac_bars_gap_exceeds_cost"]),
            "label": "INDICATIVE ONLY: candle closes are not simultaneous executable bid/ask prices; no profitability claim is made",
            "candles_compared": int(sum(r["bars"] for r in rows) * 2)}


def run(cfg, assets=None, capital=None, timeframe="1h") -> dict:
    store = Store(cfg["storage"]["db_path"])
    ex = executable(cfg, store, assets, capital)
    ind = indicative(cfg, store, timeframe, assets)
    verdict = ex.get("verdict") or ("UNVERIFIED: no recorded order books, only indicative candle evidence" if ind["status"] == "ok"
                                    else "UNVERIFIED: no data")
    return {"family": "xarb", "status": "ok" if ex.get("status") == "ok" or ind["status"] == "ok" else "no_data",
            "data_mode": "recorded_order_books+indicative_candles", "executable": ex, "indicative": ind,
            "strategies": ex.get("strategies", []), "verdict": verdict}

