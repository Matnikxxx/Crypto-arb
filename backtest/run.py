"""Backtests on STORED data (never synthetic):
  statarb : candles from the SQLite store, candle execution model (approximate, labelled).
  xarb    : recorded order-book snapshots, book-walk execution model.
  python -m backtest.run --strategy statarb --exchange okx --pair ETH/USDT,BTC/USDT --timeframe 1h [--start 2025-01-01] [--end ...]
  python -m backtest.run --strategy xarb [--assets BTC,ETH] [--start ...]
Common: --capital 100 --fee-mult 1 --slippage-bps 5 --latency-ms 500 --set key=value (any platform config key)."""
from __future__ import annotations

import argparse
import sys
from collections import Counter

import pandas as pd

from core import config as PC
from core.util import tf_ms
from cryptoconn.models import OrderBook
from cryptoconn.symbols import canon_asset
from marketdata.store import Store
from marketdata.universe import taker_fee_bps
from reporting import results
from risk.manager import Limits, RiskManager
from statarb.strategy import PairParams, PairsStrategy
from xarb.opportunity import Params
from xarb.strategy import XArbStrategy, prefunded_portfolio, venue_meta

from . import metrics as M
from .broker import SimBroker
from .engine import Engine
from .portfolio import Portfolio, base_quote


def _ms(s):
    return None if s is None else int(pd.Timestamp(s, tz="UTC").value // 1_000_000) if not isinstance(s, (int, float)) else int(s)


def run_pairs(store: Store, cfg: dict, exchange, sym_y, sym_x, timeframe, start=None, end=None, params: dict | None = None,
              capital=None, static_fit=None, fee_mult=None, slippage_bps=None, latency_ms=None, mc_runs=None, light=False,
              trade_from=None) -> dict:
    """light=True skips heavy extras (Monte Carlo, curves, signals) for research loops."""
    sc = cfg["statarb"]
    P = PairParams.from_dict({**sc, **(params or {})})
    capital = capital or cfg["backtest"]["capital"]
    qy, qx = base_quote(sym_y)[1], base_quote(sym_x)[1]
    if qy != qx:
        raise ValueError(f"legs must share a quote currency ({sym_y} vs {sym_x}); USD/USDT/USDC are never mixed")
    if P.spread_type == "hedge" and P.hedge_method == "static" and static_fit is None:
        raise ValueError("static hedge requires static_fit=(alpha, beta) estimated on a training window before `start`")
    fee, src = taker_fee_bps(exchange, store.market(exchange, sym_y), cfg["fees"])
    pf = Portfolio(qy, {exchange: capital}, allow_short=P.allow_short, short_cost_bps_per_day=sc["short_cost_bps_per_day"])
    br = SimBroker({exchange: fee}, slippage_bps=cfg["backtest"]["candle_slippage_bps"] if slippage_bps is None else slippage_bps,
                   latency_ms=cfg["execution"]["latency_ms"] if latency_ms is None else latency_ms,
                   max_participation=cfg["execution"]["max_participation"], tf_ms=tf_ms(timeframe),
                   fee_multiplier=cfg["backtest"]["fee_multiplier"] if fee_mult is None else fee_mult)
    risk = RiskManager(Limits.from_cfg(cfg["risk"]))
    st = PairsStrategy(exchange, sym_y, sym_x, P, static_fit=static_fit, record_signals=not light, trade_from=_ms(trade_from))
    eng = Engine(st, br, pf, risk, bar_ms=tf_ms(timeframe))
    events = ((r[0], "bar", (r[1], r[2], (r[0], *r[4:]))) for r in store.iter_candles([(exchange, sym_y, timeframe), (exchange, sym_x, timeframe)], _ms(start), _ms(end)))
    eng.run(events)
    closed = [{**t, "exit_reason": st.exit_reason.get(t["trade_id"]), **st.entry_info.get(t["trade_id"], {})} for t in pf.closed]
    tf0 = _ms(trade_from)
    curve = [c for c in eng.curve if tf0 is None or c[0] >= tf0]      # warm-up bars (no trading allowed) are not scored
    eng.curve = curve
    m = M.summarize(curve, closed, capital, fees=pf.fees, slippage=pf.slippage, financing=pf.financing,
                    rejected=eng.rejected, partials=eng.partials, events=eng.events)
    m["open_trades_at_end"] = len(pf.trades)
    m["exit_reasons"] = dict(Counter(t["exit_reason"] for t in closed))
    out = {"family": "statarb", "strategy": st.name, "exchange": exchange, "pair": [sym_y, sym_x], "timeframe": timeframe,
           "params": {**vars(P)}, "static_fit": static_fit, "metrics": m, "data_mode": "historical_candles",
           "execution_model": "candle (next-bar open + slippage bps, volume participation cap): APPROXIMATE, no intrabar liquidity",
           "fees": {"taker_bps": fee, "source": src, "multiplier": br.fee_mult}, "skipped_signals": st.skipped,
           "risk": risk.summary()}
    if not light:
        ref = store.candles(exchange, sym_y, timeframe, _ms(start), _ms(end))["close"]
        out["regimes"] = M.by_regime(closed, M.regimes(ref)) if len(ref) else {}
        out["monte_carlo"] = M.monte_carlo(closed, capital, cfg["backtest"]["monte_carlo_runs"] if mc_runs is None else mc_runs)
        out["equity_curve"] = M.downsample(eng.curve)
        out["signals"] = M.downsample(st.signals)
        out["trades"] = closed[-500:]
        out["rejected"] = eng.rejected[-200:]
        out["partials"] = eng.partials[-200:]
        out["assumptions"] = assumptions("statarb", cfg)
        out["data_sources"] = {"store": store.path, "series": [[exchange, sym_y, timeframe], [exchange, sym_x, timeframe]]}
    return out


def snapshot_events(store: Store, start=None, end=None, symbols=None):
    for ts, ex, sym, tsx, src, bids, asks in store.iter_snapshots(_ms(start), _ms(end), symbols):
        yield ts, "book", OrderBook(ex, sym, [tuple(b) for b in bids], [tuple(a) for a in asks], tsx, ts, None, f"recorded_{src}")


def xarb_groups(store: Store, cfg: dict, assets=None, quote=None, latency_ms=None) -> tuple[str, dict]:
    """Group recorded series by canonical (base, quote) using stored market metadata. One quote per run."""
    snap = store.snapshot_stats()
    found = {}
    for r in snap.itertuples():
        mk = store.market(r.exchange, r.symbol)
        if not mk:
            continue                                     # no metadata => equivalence unverified => excluded
        b, q = canon_asset(mk["base"]), canon_asset(mk["quote"])
        if assets and b not in {canon_asset(a) for a in assets}:
            continue
        found.setdefault((b, q), {})[r.exchange] = (r.symbol, mk)
    found = {k: v for k, v in found.items() if len(v) >= 2}
    if not found:
        return None, {}
    quote = quote or Counter(q for (_, q) in found).most_common(1)[0][0]
    lat = cfg["execution"]["latency_ms"] if latency_ms is None else latency_ms
    groups = {}
    for (b, q), exs in found.items():
        if q != quote:
            continue
        groups[f"{b}/{q}:spot"] = {ex: venue_meta(ex, sym, mk, *taker_fee_bps(ex, mk, cfg["fees"]), lat) for ex, (sym, mk) in exs.items()}
    return quote, groups


def run_xarb(store: Store, cfg: dict, assets=None, start=None, end=None, params: dict | None = None, capital=None,
             fee_mult=None, latency_ms=None, light=False) -> dict:
    xc = cfg["xarb"]
    capital = capital or cfg["backtest"]["capital"]
    lat = cfg["execution"]["latency_ms"] if latency_ms is None else latency_ms
    quote, groups = xarb_groups(store, cfg, assets, latency_ms=lat)
    if not groups:
        return {"family": "xarb", "status": "no_data", "data_mode": "recorded_order_books",
                "detail": "no recorded order-book snapshots for an instrument on >= 2 exchanges; run the capture workflow first"}
    p = Params(max_notional=xc["max_notional_quote"], min_net_edge_bps=xc["min_net_edge_bps"], slippage_buffer_bps=cfg["execution"]["slippage_buffer_bps"],
               latency_vol_bps_per_sqrt_s=xc["latency_vol_bps_per_sqrt_s"], max_age_ms=cfg["risk"]["max_data_age_ms"], mode=xc["mode"],
               transfer_delay_min=xc["transfer"]["default_delay_min"], transfer_fee_quote=xc["transfer"]["default_withdraw_fee_quote"],
               transfer_risk_z=xc["transfer"]["risk_z"], transfer_vol_bps_per_sqrt_min=xc["transfer"]["assumed_vol_bps_per_sqrt_min"])
    for k, v in (params or {}).items():
        if k == "max_notional_quote":
            p.max_notional = v
        elif hasattr(p, k):
            setattr(p, k, v)
    exchanges = sorted({ex for g in groups.values() for ex in g})
    symbols = sorted({v["symbol"] for g in groups.values() for v in g.values()})
    first = {}
    for ts, _, ob in snapshot_events(store, start, end, symbols):
        k = (ob.exchange, base_quote(ob.symbol)[0])
        if k not in first and ob.bids and ob.asks:
            first[k] = (ob.bids[0][0] + ob.asks[0][0]) / 2
        if len(first) >= sum(len(g) for g in groups.values()):
            break
    pf = prefunded_portfolio(capital, quote, exchanges, first, xc["inventory_split"])
    fees = {ex: v["taker_bps"] for g in groups.values() for ex, v in g.items()}
    br = SimBroker(fees, latency_ms=lat, max_wait_ms=cfg["execution"]["max_book_wait_ms"],
                   fee_multiplier=cfg["backtest"]["fee_multiplier"] if fee_mult is None else fee_mult)
    risk = RiskManager(Limits.from_cfg(cfg["risk"]))
    st = XArbStrategy(groups, p)
    eng = Engine(st, br, pf, risk, record_every_ms=1000)
    eq0 = pf.equity()
    eng.run(snapshot_events(store, start, end, symbols))
    m = M.summarize(eng.curve, pf.closed, eq0, fees=pf.fees, slippage=pf.slippage, rejected=eng.rejected, partials=eng.partials, events=eng.events)
    m["arb_net_pnl"] = sum(t["net_pnl"] for t in pf.closed)
    m["inventory_mtm_pnl"] = m.get("net_pnl", 0) - m["arb_net_pnl"]
    m["open_trades_at_end"] = len(pf.trades)
    out = {"family": "xarb", "strategy": "xarb-prefunded" if p.mode == "prefunded" else "xarb-transfer", "quote": quote,
           "instruments": {g: sorted(v) for g, v in groups.items()}, "params": {**vars(p)}, "metrics": m,
           "scan": st.stats(), "data_mode": "recorded_order_books", "risk": risk.summary(),
           "execution_model": "book walk on the first recorded snapshot after per-exchange latency; partial fills from displayed depth",
           "fees": {ex: {"taker_bps": v["taker_bps"], "source": v["fee_source"]} for g in groups.values() for ex, v in g.items()}}
    if not light:
        out.update(equity_curve=M.downsample(eng.curve), trades=pf.closed[-500:], opportunities=st.opps[-300:],
                   rejected=eng.rejected[-200:], partials=eng.partials[-200:], monte_carlo=M.monte_carlo(pf.closed, eq0, cfg["backtest"]["monte_carlo_runs"]),
                   assumptions=assumptions("xarb", cfg), data_sources={"store": store.path, "symbols": symbols})
    return out


def assumptions(family, cfg) -> list[str]:
    common = ["Simulation only: no orders are sent anywhere.",
              f"Fees: taker on every fill (exchange-published via ccxt where available, else {cfg['fees']['default_taker_bps']} bps default); multiplier {cfg['backtest']['fee_multiplier']}.",
              "Missing data is never filled; bars/books that are absent simply produce no signal or fill."]
    if family == "statarb":
        return common + ["Candle model: fills at the next bar open +/- slippage bps; volume participation cap; no intrabar path or spread information (APPROXIMATE).",
                         f"Short legs are modelled as margin/perpetual shorts with {cfg['statarb']['short_cost_bps_per_day']} bps/day financing; spot accounts cannot short.",
                         "Hedge ratios and z-scores use only past data (incremental model)."]
    return common + ["Pre-funded inventory on each exchange at the first observed mid; no setup trades/fees are simulated.",
                     "No transfers between exchanges in pre-funded mode; inventory drift is reported.",
                     "Each leg executes against the first recorded book after that exchange's latency; snapshot spacing limits timing precision.",
                     "Equity includes mark-to-market of held inventory (inventory_mtm_pnl) separately from arbitrage PnL (arb_net_pnl)."]


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--strategy", choices=["statarb", "xarb"], required=True)
    ap.add_argument("--exchange"); ap.add_argument("--pair"); ap.add_argument("--timeframe")
    ap.add_argument("--assets"); ap.add_argument("--start"); ap.add_argument("--end")
    ap.add_argument("--capital", type=float); ap.add_argument("--fee-mult", type=float); ap.add_argument("--slippage-bps", type=float)
    ap.add_argument("--latency-ms", type=int); ap.add_argument("--params", default="", help="JSON dict of strategy params")
    ap.add_argument("--set", action="append", default=[]); ap.add_argument("--label", default="")
    a = ap.parse_args(argv)
    import json
    cfg = PC.load(overrides=a.set)
    store = Store(cfg["storage"]["db_path"])
    params = json.loads(a.params) if a.params else None
    if a.strategy == "statarb":
        ex = a.exchange or cfg["statarb"]["exchange"]
        tf = a.timeframe or cfg["statarb"]["timeframe"]
        if not a.pair:
            print("--pair Y,X required (e.g. ETH/USDT,BTC/USDT)"); return 2
        y, x = [s.strip() for s in a.pair.split(",")]
        fit = None
        if (params or {}).get("hedge_method", cfg["statarb"]["hedge_method"]) == "static":
            from statarb.stats import ols
            import numpy as np
            st0 = _ms(a.start)
            if st0 is None:
                print("static hedge needs --start; the fit uses data BEFORE start only"); return 2
            py = store.candles(ex, y, tf, None, st0)["close"]; px = store.candles(ex, x, tf, None, st0)["close"]
            j = pd.concat([py, px], axis=1).dropna()
            if len(j) < 50:
                print("not enough pre-start history for a static fit"); return 2
            al, be, _ = ols(np.log(j.iloc[:, 0].values), np.log(j.iloc[:, 1].values)); fit = (al, be)
        r = run_pairs(store, cfg, ex, y, x, tf, a.start, a.end, params, a.capital, fit, a.fee_mult, a.slippage_bps, a.latency_ms)
    else:
        r = run_xarb(store, cfg, [s.strip() for s in a.assets.split(",")] if a.assets else None, a.start, a.end, params, a.capital, a.fee_mult, a.latency_ms)
    r["config_fingerprint"] = PC.fingerprint(cfg)
    r["label"] = a.label
    rid = results.save("backtests", r, summary_keys=("family", "strategy", "label", "data_mode", "metrics.trades", "metrics.roi",
                                                     "metrics.max_drawdown", "metrics.sharpe", "metrics.days", "status"))
    m = r.get("metrics", {})
    print(f"{rid}: trades={m.get('trades')} roi={m.get('roi')} maxdd={m.get('max_drawdown')} {r.get('status', '')} {r.get('detail', '')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
