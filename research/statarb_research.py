"""Statistical-arbitrage research on stored candles (one exchange, one timeframe, one quote currency).
Process (strategies/STATISTICAL_ARBITRAGE_STRATEGY.md §§5, 8, 13, adapted to crypto):
  1 chronological split: train | validation | untouched test (no shuffling)
  2 pair discovery on TRAIN only (correlation pre-filter -> Engle-Granger + BH-FDR -> ADF/KPSS -> half-life ->
    hedge stability -> CUSUM structural break; Johansen rank reported)
  3 parameter search (grid or random) evaluated by walk-forward over train+validation: each fold trades only an unseen
    segment after warming the model on earlier data; static hedges are fitted strictly before each segment
  4 ranking by a robustness-aware score (never ROI alone), neighbour-stability check for parameter fragility
  5 the chosen configurations are run ONCE on the untouched test split, with cost/slippage sensitivity, regimes and
    Monte Carlo; reuse of a test window is detected and flagged
Every evaluated configuration (failed ones included) is kept in the report."""
from __future__ import annotations

import hashlib
import itertools
import json
import multiprocessing
import random
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd

from backtest.run import run_pairs
from core.util import iso, read_json, tf_ms, write_json
from cryptoconn.symbols import canon_asset
from marketdata.store import Store
from statarb import stats
from statarb.discovery import screen_pairs

_W = {}


def _init(db_path, cfg):
    _W["store"], _W["cfg"] = Store(db_path), cfg


def _static_fit(store, ex, y, x, tf, end_ms):
    py, px = store.candles(ex, y, tf, None, end_ms)["close"], store.candles(ex, x, tf, None, end_ms)["close"]
    j = pd.concat([py, px], axis=1).dropna()
    if len(j) < 50:
        return None
    a, b, _ = stats.ols(np.log(j.iloc[:, 0].values), np.log(j.iloc[:, 1].values))
    return (a, b)


def _eval_task(task):
    """One (pair, params) config across walk-forward folds. Runs in a worker process."""
    store, cfg = _W["store"], _W["cfg"]
    ex, tf, y, x, params, folds, warm_ms, capital = task
    out = {"pair": [y, x], "params": params, "folds": []}
    for fs, fe in folds:
        fit = _static_fit(store, ex, y, x, tf, fs) if params.get("hedge_method") == "static" else None
        if params.get("hedge_method") == "static" and fit is None:
            out["folds"].append({"start": fs, "error": "insufficient pre-fold data for static fit"})
            continue
        try:
            r = run_pairs(store, cfg, ex, y, x, tf, fs - warm_ms, fe, params, capital, fit, light=True, trade_from=fs)
        except Exception as e:
            out["folds"].append({"start": fs, "error": f"{type(e).__name__}: {e}"})
            continue
        m = r["metrics"]
        out["folds"].append({"start": fs, "end": fe, **{k: m.get(k) for k in ("trades", "net_pnl", "roi", "max_drawdown", "sharpe",
                                                                                  "win_rate", "profit_factor", "fees", "events_processed")}})
    ok = [f for f in out["folds"] if "error" not in f]
    tr = sum(f["trades"] for f in ok)
    pnl = sum(f["net_pnl"] for f in ok)
    sh = [f["sharpe"] or 0.0 for f in ok]
    out.update(oos_trades=tr, oos_net_pnl=pnl, fold_positive_frac=(sum(f["net_pnl"] > 0 for f in ok) / len(ok)) if ok else 0.0,
               mean_sharpe=float(np.mean(sh)) if sh else 0.0, worst_dd=min((f["max_drawdown"] for f in ok), default=0.0),
               candles=sum(f["events_processed"] for f in ok))
    gp = sum(f["net_pnl"] for f in ok if f["net_pnl"] > 0)
    gl = -sum(f["net_pnl"] for f in ok if f["net_pnl"] < 0)
    out["fold_profit_factor"] = gp / gl if gl > 0 else (None if gp == 0 else float("inf"))
    return out


def score(e, min_trades) -> float:
    """Robustness-aware score: average fold Sharpe x consistency, penalised by drawdown; ineligible configs score -inf.
    Eligibility: enough OOS trades and positive total OOS net PnL."""
    if e["oos_trades"] < min_trades or e["oos_net_pnl"] <= 0:
        return float("-inf")
    return e["mean_sharpe"] * e["fold_positive_frac"] - 2 * abs(e["worst_dd"])


def param_space(grid: dict, mode: str, n_random: int, seed: int) -> list[dict]:
    keys = sorted(grid)
    full = [dict(zip(keys, v)) for v in itertools.product(*(grid[k] for k in keys))]
    full = [p for p in full if p.get("z_exit", 0) < p.get("z_entry", 9) < p.get("z_stop", 99)]
    if mode == "random" and n_random < len(full):
        return random.Random(seed).sample(full, n_random)
    return full


def neighbours(p: dict, grid: dict) -> list[dict]:
    out = []
    for k, vals in grid.items():
        if k not in p or p[k] not in vals:
            continue
        i = vals.index(p[k])
        for j in (i - 1, i + 1):
            if 0 <= j < len(vals):
                out.append({**p, k: vals[j]})
    return out


def pick_universe(store: Store, exchange, timeframe, assets=None):
    s = store.series()
    s = s[(s.exchange == exchange) & (s.timeframe == timeframe)]
    by_q = {}
    for sym in s.symbol:
        mk = store.market(exchange, sym)
        if not mk:
            continue
        b, q = canon_asset(mk["base"]), canon_asset(mk["quote"])
        if assets and b not in {canon_asset(a) for a in assets}:
            continue
        by_q.setdefault(q, []).append(sym)
    if not by_q:
        return None, []
    q = max(by_q, key=lambda k: len(by_q[k]))
    return q, sorted(by_q[q])


def run(cfg: dict, exchange=None, timeframe=None, assets=None, search=None, n_random=None, workers=None, capital=None,
        lock_path="results/research/test_locks.json", top_k=3) -> dict:
    sc, rc = cfg["statarb"], cfg["research"]
    ex, tf = exchange or sc["exchange"], timeframe or sc["timeframe"]
    store = Store(cfg["storage"]["db_path"])
    quote, syms = pick_universe(store, ex, tf, assets)
    rep = {"family": "statarb", "exchange": ex, "timeframe": tf, "quote": quote, "symbols": syms, "data_mode": "historical_candles"}
    if len(syms) < 2:
        return {**rep, "status": "no_data", "detail": f"need >= 2 stored {tf} series on {ex} with one quote currency; run the history workflow"}
    panel = store.panel(ex, syms, tf).sort_index()
    rep["candles_available"] = int(panel.notna().sum().sum())
    n = len(panel)
    i_tr, i_va = int(n * rc["train_frac"]), int(n * (rc["train_frac"] + rc["val_frac"]))
    t = panel.index.as_unit("ms").asi8
    rep["splits"] = {"train": [iso(t[0]), iso(t[i_tr - 1])], "validation": [iso(t[i_tr]), iso(t[i_va - 1])], "test": [iso(t[i_va]), iso(t[-1])],
                     "bars": [i_tr, i_va - i_tr, n - i_va]}
    train = panel.iloc[:i_tr]
    cand = screen_pairs(np.log(train), sc)
    rep["discovery"] = {"tested_pairs": int(len(cand)), "valid": int((cand.get("status") == "valid").sum()) if len(cand) else 0,
                        "selected": int(cand["selected"].sum()) if len(cand) else 0,
                        "rejection_reasons": cand["reason"].value_counts().to_dict() if len(cand) else {},
                        "pairs": json.loads(cand.to_json(orient="records")) if len(cand) else []}
    sel = cand[cand["selected"]] if len(cand) else cand
    if sel is None or not len(sel):
        rep.update(status="no_valid_pairs", verdict="FAIL: no pair passed the statistical screens on the training window")
        return rep
    grid = rc["statarb_grid"]
    space = param_space(grid, search or rc["search"], n_random or rc["n_random"], rc["seed"])
    # walk-forward folds over train+validation: the first fold starts after half the training window
    lo = int(i_tr * 0.5)
    edges = np.linspace(lo, i_va, rc["wf_folds"] + 1).astype(int)
    folds = [(int(t[a]), int(t[b - 1]) + tf_ms(tf)) for a, b in zip(edges[:-1], edges[1:]) if b > a]
    warm = max(grid.get("lookback", [sc["lookback"]])) * 2 * tf_ms(tf)
    capital = capital or cfg["backtest"]["capital"]
    tasks = [(ex, tf, r["y"], r["x"], {**p}, folds, warm, capital) for r in sel.to_dict("records") for p in space]
    rep["search"] = {"mode": search or rc["search"], "configs_per_pair": len(space), "tasks": len(tasks), "folds": [[iso(a), iso(b)] for a, b in folds]}
    with ProcessPoolExecutor(workers or rc["workers"], mp_context=multiprocessing.get_context("spawn"), initializer=_init,
                             initargs=(cfg["storage"]["db_path"], cfg)) as pool:
        evals = list(pool.map(_eval_task, tasks, chunksize=4))
    for e in evals:
        e["score"] = score(e, rc["min_trades"])
    rep["candles_processed_in_search"] = int(sum(e["candles"] for e in evals))
    by_key = {(tuple(e["pair"]), json.dumps(e["params"], sort_keys=True)): e for e in evals}
    for e in evals:
        nb = [by_key.get((tuple(e["pair"]), json.dumps(q, sort_keys=True))) for q in neighbours(e["params"], grid)]
        nb = [x for x in nb if x]
        e["neighbour_stability"] = (sum(x["score"] > float("-inf") for x in nb) / len(nb)) if nb else None
    ranked = sorted(evals, key=lambda e: e["score"], reverse=True)
    rep["experiments"] = [{k: e[k] for k in ("pair", "params", "oos_trades", "oos_net_pnl", "fold_positive_frac", "mean_sharpe",
                                             "worst_dd", "fold_profit_factor", "score", "neighbour_stability")} for e in ranked]
    chosen = [e for e in ranked if e["score"] > float("-inf")][:top_k]
    if not chosen:
        rep.update(status="no_eligible_config", verdict=f"FAIL: no configuration had >= {rc['min_trades']} walk-forward trades with positive net PnL")
        return rep
    # ---- untouched test split: evaluated once, reuse is flagged --------------------------------
    test_start, test_end = int(t[i_va]), int(t[-1]) + tf_ms(tf)
    sig = hashlib.sha256(json.dumps([[c["pair"], c["params"]] for c in chosen], sort_keys=True).encode()).hexdigest()[:12]
    locks = read_json(lock_path, {})
    lk = f"statarb|{ex}|{tf}|{test_start}|{test_end}"
    prior = locks.get(lk)
    rep["test_window_reused"] = bool(prior and prior["selection"] != sig)
    locks.setdefault(lk, {"selection": sig, "first_used": iso(test_start)})
    locks[lk]["uses"] = locks[lk].get("uses", 0) + 1
    write_json(lock_path, locks)
    rep["strategies"] = []
    for rank, c in enumerate(chosen, 1):
        y, x = c["pair"]
        fit = _static_fit(store, ex, y, x, tf, test_start) if c["params"].get("hedge_method") == "static" else None
        res = run_pairs(store, cfg, ex, y, x, tf, test_start - warm, test_end, c["params"], capital, fit, trade_from=test_start)
        sens = {}
        for fm in (0.5, 1.0, 1.5, 2.0):
            sens[f"fee_x{fm}"] = run_pairs(store, cfg, ex, y, x, tf, test_start - warm, test_end, c["params"], capital, fit, fee_mult=fm,
                                           light=True, trade_from=test_start)["metrics"].get("net_pnl")
        for sb in (0.0, 10.0, 20.0):
            sens[f"slippage_{sb:g}bps"] = run_pairs(store, cfg, ex, y, x, tf, test_start - warm, test_end, c["params"], capital, fit,
                                                    slippage_bps=sb, light=True, trade_from=test_start)["metrics"].get("net_pnl")
        res["sensitivity_net_pnl"] = sens
        pr = next((p for p in rep["discovery"]["pairs"] if p.get("y") == y and p.get("x") == x), {})
        res["pair_statistics"] = {k: pr.get(k) for k in ("corr", "price_corr", "eg_p", "fdr_q", "adf_p", "kpss_p", "half_life", "beta",
                                                         "beta_drift", "mean_shift_sd", "var_ratio", "johansen_rank")}
        res["walk_forward"] = {k: c[k] for k in ("folds", "oos_trades", "oos_net_pnl", "fold_positive_frac", "mean_sharpe", "worst_dd",
                                                 "score", "neighbour_stability")}
        res["rank"] = rank
        res["name"] = f"statarb {y}~{x} {ex} {tf} z{c['params'].get('z_entry')}/{c['params'].get('z_exit')}/{c['params'].get('z_stop')} " \
                      f"lb{c['params'].get('lookback')} {c['params'].get('hedge_method')}"
        res["gates"], res["verdict"] = gates(res, cfg, rep["test_window_reused"])
        rep["strategies"].append(res)
    rep["status"] = "ok"
    rep["verdict"] = "PASS: " + ", ".join(s["name"] for s in rep["strategies"] if s["verdict"].startswith("PASS")) \
        if any(s["verdict"].startswith("PASS") for s in rep["strategies"]) else "FAIL: no strategy passed every research gate on the test split"
    return rep


def gates(res, cfg, reused) -> tuple[dict, str]:
    """Pass conditions (spec §13). All must hold for a paper-trading candidate."""
    m, wf, rc = res["metrics"], res["walk_forward"], cfg["research"]
    sens = res["sensitivity_net_pnl"]
    reg = res.get("regimes") or {}
    g = {
        "positive_net_test": (m.get("net_pnl") or 0) > 0,
        "enough_test_trades": (m.get("trades") or 0) >= max(3, rc["min_trades"] // 2),
        "acceptable_drawdown": abs(m.get("max_drawdown") or 0) <= cfg["risk"]["max_drawdown_pct"],
        "statistical_evidence": (res["pair_statistics"].get("fdr_q") or 1) <= cfg["statarb"]["fdr_alpha"],
        "parameter_robustness": (wf.get("neighbour_stability") or 0) >= 0.5,
        "cost_sensitivity": (sens.get("fee_x2.0") or -1) > 0 and (sens.get("slippage_10bps") or -1) > 0,
        "regime_stability": sum(1 for k, v in reg.items() if k != "warmup" and v["trades"] >= 2 and v["net_pnl"] > 0) >= 2,
        "walk_forward_consistency": wf.get("fold_positive_frac", 0) >= 0.5,
        "fresh_test_window": not reused,
        "no_lookahead": True,       # enforced by construction: incremental model + engine ordering (see tests)
    }
    failed = [k for k, v in g.items() if not v]
    return g, "PASS (paper-trading candidate; still simulated evidence only)" if not failed else "FAIL: " + ", ".join(failed)
