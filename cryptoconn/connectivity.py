"""Public connectivity test. Reports what ACTUALLY worked; an exchange is 'connected' only if live calls passed.
  python -m cryptoconn.connectivity [--only binance,bybit] [--exclude x] [--ws-seconds 20] [--out results/connectivity]
Bounded runtime; no keys; read-only public endpoints."""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor

from . import config as C
from . import errors as E
from .registry import NATIVE_WS
from .rest import RestClient
from .symbols import canon_asset
from .ws.protocols import Binance, Bybit, Coinbase, Kraken, OKX
from .ws.runner import WsFeed

CORE = ("markets", "ticker", "order_book", "ohlcv")


def _step(res, name, fn):
    t0 = time.perf_counter()
    try:
        detail = fn()
        res["steps"][name] = {"ok": True, "latency_ms": round((time.perf_counter() - t0) * 1000), "detail": detail}
        return True
    except E.ConnError as ex:
        res["steps"][name] = {"ok": False, "category": ex.category, "latency_ms": round((time.perf_counter() - t0) * 1000), "detail": str(ex)[:250]}
    except Exception as ex:
        res["steps"][name] = {"ok": False, "category": E.classify(ex), "latency_ms": round((time.perf_counter() - t0) * 1000),
                              "detail": f"{type(ex).__name__}: {str(ex)[:200]}"}
    return False


def pick_symbols(client, prefs, n=2):
    spot = {m.symbol: m for m in client.spot_markets(include_unknown=True)}
    return [s for s in prefs if s in spot][:n] or [s for s in spot if canon_asset(spot[s].base) == "BTC"][:1]


def test_rest(ex_id, cfg, client=None) -> dict:
    res = {"exchange": ex_id, "steps": {}, "status": "failed", "spot_pairs": None, "total_markets": None, "test_symbols": []}
    try:
        client = client or RestClient(ex_id, options=cfg.get("ccxt_options"), timeout_ms=cfg["timeout_ms"], retries=cfg["retries"],
                                      rate_limit_ms=cfg.get("rate_limit_ms"), markets_ttl=cfg.get("markets_ttl_s", 3600))
    except Exception as ex:
        res["steps"]["init"] = {"ok": False, "category": "unsupported", "detail": f"{type(ex).__name__}: {ex}"}
        return res
    res["declared"] = {c: bool(client.ex.has.get(c)) for c in ("fetchTime", "fetchTicker", "fetchTickers", "fetchOrderBook", "fetchTrades", "fetchOHLCV")}
    res["rate_limit_ms"] = client.ex.rateLimit
    ok_h = _step(res, "health", lambda: client.health())

    def markets():
        ms = client.markets()
        spot = client.spot_markets()
        res["total_markets"], res["spot_pairs"] = len(ms), len(spot)
        res["spot_pairs_unknown_status"] = sum(1 for m in ms if m.spot and not m.contract and m.active is None)
        res["spot_pairs_inactive"] = sum(1 for m in ms if m.spot and not m.contract and m.active is False)
        if not client.spot_markets(include_unknown=True):
            raise E.ConnError("exchange_error", "no tradable spot markets")
        res["test_symbols"] = pick_symbols(client, cfg["test_symbols"])
        if not res["test_symbols"]:
            raise E.ConnError("bad_symbol", f"none of {cfg['test_symbols']} listed")
        return {"spot": len(spot), "total": len(ms)}
    ok_m = _step(res, "markets", markets)
    if not ok_m:
        res["status"] = "restricted" if res["steps"]["markets"].get("category") == "restricted" else "failed"
        if not ok_h and res["steps"]["health"].get("category") == "restricted":
            res["status"] = "restricted"
        return res
    sym = res["test_symbols"][0]
    m = next(x for x in client.spot_markets(include_unknown=True) if x.symbol == sym)
    res["precision_sample"] = {"symbol": sym, "price_precision": m.price_precision, "amount_precision": m.amount_precision,
                               "precision_mode": m.precision_mode, "min_amount": m.min_amount, "min_cost": m.min_cost, "taker": m.taker, "maker": m.maker}
    res["timeframes"] = client.timeframes()
    _step(res, "timeframes", lambda: {"n": len(res["timeframes"]), "has_cfg_tf": cfg["timeframe"] in res["timeframes"]} if res["timeframes"] else (_ for _ in ()).throw(E.ConnError("unsupported", "no timeframes advertised")))

    def ticker():
        t = client.ticker(sym)
        if not t.last and not (t.bid and t.ask):
            raise E.ConnError("exchange_error", "ticker has no price")
        return {"bid": t.bid, "ask": t.ask, "last": t.last, "spread_bps": t.spread_bps, "exchange_ts_ms": t.exchange_ts_ms}
    _step(res, "ticker", ticker)
    _step(res, "tickers_bulk", lambda: {"n": len(client.tickers(res["test_symbols"][:1]))})   # some exchanges allow one symbol per call

    def bba():
        r = client.best_bid_ask(sym)
        if not r["bid"] or not r["ask"] or r["bid"][0] >= r["ask"][0]:
            raise E.ConnError("exchange_error", f"invalid best bid/ask {r}")
        return {"bid": r["bid"][0], "ask": r["ask"][0], "source": r["source"]}
    _step(res, "best_bid_ask", bba)

    def ob():
        b = client.order_book(sym, 20)
        if not b.bids or not b.asks or b.crossed:
            raise E.ConnError("exchange_error", "empty or crossed book")
        bp, ap = [x[0] for x in b.bids], [x[0] for x in b.asks]
        if bp != sorted(bp, reverse=True) or ap != sorted(ap):
            raise E.ConnError("exchange_error", "book not sorted")
        return {"bids": len(b.bids), "asks": len(b.asks), "exchange_ts_ms": b.exchange_ts_ms, "nonce": b.nonce}
    _step(res, "order_book", ob)
    _step(res, "order_book_depth", lambda: {"levels": min(len(x) for x in (lambda b: (b.bids, b.asks))(client.order_book(sym, 100)))})
    _step(res, "trades", lambda: {"n": len(client.trades(sym, 20))} if client.trades(sym, 20) else (_ for _ in ()).throw(E.ConnError("exchange_error", "no trades")))

    def candles():
        c = client.ohlcv(sym, cfg["timeframe"], 20)
        if not c or any(x.high < x.low for x in c) or [x.ts_ms for x in c] != sorted(x.ts_ms for x in c):
            raise E.ConnError("exchange_error", "empty/invalid candles")
        return {"n": len(c), "first_ts_ms": c[0].ts_ms, "last_ts_ms": c[-1].ts_ms}
    _step(res, "ohlcv", candles)
    core = [res["steps"].get(s, {}).get("ok") for s in CORE]
    res["status"] = "connected" if all(core) else "partial" if any(core) else "failed"
    res["latency_ms"] = {k: v["latency_ms"] for k, v in res["steps"].items()}
    res["retries_used"], res["calls"] = client.retries_used, client.calls
    return res


def build_protocol(ex_id, cfg, client, markets):
    if ex_id in ("binance", "binanceus"):
        async def snap(sym):
            return await asyncio.to_thread(client.order_book, sym, 1000)
        return Binance(markets, snap, host=cfg.get("ws_host", "stream.binance.com:9443"))
    return {"bybit": Bybit, "okx": OKX, "kraken": Kraken, "coinbase": Coinbase}[ex_id](markets)


async def test_ws(ex_id, cfg, client, symbols, seconds) -> dict:
    out = {"exchange": ex_id, "ok": False}
    if ex_id not in NATIVE_WS:
        return {**out, "status": "not_implemented", "detail": "no native WS adapter"}
    try:
        markets = {s: client.ex.markets[s] for s in symbols}
        rest_mid = {}
        for s in symbols:
            try:
                r = client.best_bid_ask(s)
                rest_mid[s] = (r["bid"][0] + r["ask"][0]) / 2
            except Exception:
                pass
        feed = WsFeed(ex_id, build_protocol(ex_id, cfg, client, markets), symbols, stale_after=cfg.get("ws_stale_s", 20.0))
        await asyncio.wait_for(feed.run(seconds), seconds + 30)
        h = feed.health()
        out.update(h)
        # a book that died at the end of the window is stale, but a validated book that was live counts
        best = None
        for s in symbols:
            b = feed.bba.get(s)
            if b:
                best = (s, b)
                break
        sane = None
        if best and best[0] in rest_mid:
            ws_mid = (best[1]["bid"] + best[1]["ask"]) / 2
            sane = abs(ws_mid - rest_mid[best[0]]) / rest_mid[best[0]] < 0.01
        out["ws_vs_rest_mid_ok"] = sane
        out["ok"] = (feed.status == "done" and h.get("book_updates", 0) >= 3 and feed.first_book_s is not None
                     and h.get("crossed_books", 0) == 0 and sane is not False and h.get("resyncs", 0) <= 3)
        out["status"] = "connected" if out["ok"] else feed.status if feed.status in ("restricted", "failed") else "degraded"
    except Exception as ex:
        out.update(status="failed", detail=f"{type(ex).__name__}: {str(ex)[:200]}")
    return out


def run(cfgfile=None, only=None, exclude=None, ws_seconds=20, out_dir="results/connectivity", workers=6, no_ws=False) -> dict:
    cfg = C.load(cfgfile or C.DEFAULT_PATH, only, exclude)
    ids = list(cfg["exchanges"])
    t0 = time.time()
    clients, results = {}, {}

    def one(i):
        c = RestClient(i, options=cfg["exchanges"][i].get("ccxt_options"), timeout_ms=cfg["exchanges"][i]["timeout_ms"],
                       retries=cfg["exchanges"][i]["retries"], rate_limit_ms=cfg["exchanges"][i].get("rate_limit_ms"),
                       markets_ttl=cfg["exchanges"][i].get("markets_ttl_s", 3600)) if i in _constructible(ids) else None
        clients[i] = c
        return i, test_rest(i, cfg["exchanges"][i], c)
    with ThreadPoolExecutor(min(workers, max(len(ids), 1))) as pool:
        for i, r in pool.map(one, ids):
            results[i] = r

    async def all_ws():
        jobs = {}
        for i in ids:
            s = cfg["exchanges"][i]
            r = results[i]
            if s.get("ws") and not no_ws and r["status"] in ("connected", "partial"):
                jobs[i] = test_ws(i, s, clients[i], r["test_symbols"][:2], ws_seconds)
            elif s.get("ws") and not no_ws:
                results[i]["ws"] = {"ok": False, "status": "skipped", "detail": f"REST status {r['status']}"}
        for i, res in zip(jobs, await asyncio.gather(*jobs.values())):
            results[i]["ws"] = res
    asyncio.run(all_ws())
    for i in ids:
        results[i].setdefault("ws", {"ok": False, "status": "not_tested", "detail": "ws disabled in config" if not cfg["exchanges"][i].get("ws") else "disabled by flag"})
    rep = {"generated": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "ws_seconds": ws_seconds, "runtime_s": round(time.time() - t0, 1),
           "disabled": [x for x in cfg["all"] if x not in ids], "exchanges": results}
    os.makedirs(out_dir, exist_ok=True)
    json.dump(rep, open(os.path.join(out_dir, "connectivity.json"), "w"), indent=1, default=str)
    open(os.path.join(out_dir, "connectivity.md"), "w").write(markdown(rep))
    return rep


def _constructible(ids):
    import ccxt
    return {i for i in ids if i in ccxt.exchanges}


def _pairs(r):
    u = r.get("spot_pairs_unknown_status")
    return f"{r.get('spot_pairs')}" + (f" (+{u} status unknown)" if u else "")


def markdown(rep) -> str:
    L = [f"# Crypto exchange connectivity ({rep['generated']})", "",
         f"Public endpoints only, no API keys. WS window {rep['ws_seconds']}s, total runtime {rep['runtime_s']}s. Disabled in config: {', '.join(rep['disabled']) or '-'}", "",
         "| exchange | status | spot pairs | ticker | order book | ohlcv | trades | WS | notes |", "|---|---|---|---|---|---|---|---|---|"]
    for i, r in rep["exchanges"].items():
        st = r["steps"]
        f = lambda n: ("ok %dms" % st[n]["latency_ms"]) if st.get(n, {}).get("ok") else (st[n]["category"] if n in st else "-")
        w = r.get("ws", {})
        note = "; ".join(f"{n}: {v.get('category')}" for n, v in st.items() if not v["ok"])[:160]
        L.append(f"| {i} | **{r['status']}** | {_pairs(r)} | {f('ticker')} | {f('order_book')} | {f('ohlcv')} | {f('trades')} | {w.get('status')} | {note} |")
    fails = [(i, n, v) for i, r in rep["exchanges"].items() for n, v in r["steps"].items() if not v["ok"]]
    if fails:
        L += ["", "## Failed / unsupported steps (full detail)", ""] + [f"- **{i}** `{n}` [{v.get('category')}]: {v['detail']}" for i, n, v in fails]
    L += ["", "## WebSocket details", ""]
    for i, r in rep["exchanges"].items():
        w = r.get("ws", {})
        if w.get("status") not in (None, "not_tested"):
            keys = ("messages", "book_updates", "snapshots", "gaps", "resyncs", "checksum_ok", "checksum_fail", "reconnects", "first_book_s", "latency_median_ms", "ws_vs_rest_mid_ok", "errors", "detail")
            L.append(f"- **{i}** {w.get('status')}: " + ", ".join(f"{k}={w[k]}" for k in keys if w.get(k) not in (None, [], 0)))
    return "\n".join(L)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config")
    ap.add_argument("--only")
    ap.add_argument("--exclude")
    ap.add_argument("--ws-seconds", type=float, default=20)
    ap.add_argument("--no-ws", action="store_true")
    ap.add_argument("--out", default="results/connectivity")
    a = ap.parse_args(argv)
    rep = run(a.config, a.only.split(",") if a.only else None, a.exclude.split(",") if a.exclude else None, a.ws_seconds, a.out, no_ws=a.no_ws)
    print(markdown(rep))
    if sm := os.environ.get("GITHUB_STEP_SUMMARY"):
        open(sm, "a").write(markdown(rep) + "\n")
    return 0 if any(r["status"] == "connected" for r in rep["exchanges"].values()) else 1


if __name__ == "__main__":
    sys.exit(main())
