"""Incremental historical OHLCV collection into the SQLite store.
  python -m marketdata.collect [--exchanges okx,kraken] [--assets BTC,ETH] [--timeframes 1h,4h] [--days 365]
Resumes from the last stored candle; never re-downloads what is stored; rejects invalid rows (see quality.py);
respects ccxt rate limits plus a hard per-run request budget. Reports the coverage it ACTUALLY obtained (some
exchanges, e.g. Kraken, only serve a limited recent window of candles)."""
from __future__ import annotations

import argparse
import sys
import time

from core import config as PC
from core.util import iso, now_ms, tf_ms, write_json
from cryptoconn import config as XC
from cryptoconn.errors import ConnError
from cryptoconn.rest import get_client

from . import quality
from .store import Store
from .universe import quote_for, resolve


def collect_series(client, store: Store, symbol, timeframe, days, limit, budget, now=None) -> dict:
    """Fetch forward from max(last stored + 1 bar, now - days). Returns a log dict. `budget` = [remaining_requests]."""
    now = now or now_ms()
    step = tf_ms(timeframe)
    last = store.last_ts(client.id, symbol, timeframe)
    since = last + step if last is not None else now - days * 86_400_000
    since -= since % step
    out = {"exchange": client.id, "symbol": symbol, "timeframe": timeframe, "requests": 0, "fetched": 0, "inserted": 0,
           "rejected": 0, "first_ts": None, "last_ts": None, "status": "ok", "detail": "", "reject_reasons": {}}
    while since + step <= now and budget[0] > 0:
        try:
            raw = client._call("fetchOHLCV", client.ex.fetch_ohlcv, symbol, timeframe, since, limit)
        except ConnError as e:
            out["status"], out["detail"] = e.category, str(e)[:200]
            break
        budget[0] -= 1
        out["requests"] += 1
        if not raw:
            # Exchange has nothing from `since`; jump to what it does have rather than walking empty windows forever
            if out["requests"] == 1 and last is None:
                raw = client._call("fetchOHLCV", client.ex.fetch_ohlcv, symbol, timeframe, None, limit) or []
                budget[0] -= 1
                out["requests"] += 1
                out["detail"] = "exchange returned no data for requested start; stored its available window only"
            if not raw:
                break
        good, rej = quality.validate_rows(raw, timeframe, now)
        for k, v in rej.items():
            out["reject_reasons"][k] = out["reject_reasons"].get(k, 0) + v
        out["fetched"] += len(raw)
        out["rejected"] += sum(rej.values())
        good = [r for r in good if r[0] >= since - step]
        out["inserted"] += store.insert_candles(client.id, symbol, timeframe, good)
        if good:
            out["first_ts"] = good[0][0] if out["first_ts"] is None else min(out["first_ts"], good[0][0])
            out["last_ts"] = max(out["last_ts"] or 0, good[-1][0])
        newest = max(int(r[0]) for r in raw)
        if newest + step <= since:          # no forward progress: stop rather than loop
            break
        since = newest + step
        if len(raw) < 2:
            break
    if budget[0] <= 0 and out["status"] == "ok":
        out["status"], out["detail"] = "budget_exhausted", "request budget for this run used up; re-run to continue"
    return out


def run(exchanges=None, assets=None, timeframes=None, days=None, cfg=None, store=None, client_factory=None) -> dict:
    cfg = cfg or PC.load()
    h, u = cfg["history"], cfg["universe"]
    exchanges = exchanges or h["exchanges"]
    assets = assets or u["assets"]
    timeframes = timeframes or h["timeframes"]
    days = days or h["days"]
    store = store or Store(cfg["storage"]["db_path"])
    xcfg = XC.load(only=exchanges)
    budget = [h["max_requests_per_run"]]
    run_ms = now_ms()
    report = {"generated": iso(run_ms), "exchanges": {}, "series": [], "budget_start": budget[0]}
    for ex in exchanges:
        s = xcfg["exchanges"].get(ex, xcfg["defaults"])
        try:
            client = client_factory(ex) if client_factory else get_client(ex, timeout_ms=s.get("timeout_ms", 15000), retries=s.get("retries", 2))
            ms = client.markets()
        except Exception as e:
            report["exchanges"][ex] = {"status": "failed", "detail": f"{type(e).__name__}: {str(e)[:200]}"}
            continue
        store.upsert_markets([m for m in ms if m.spot and not m.contract])
        picked = resolve(ms, assets, quote_for(ex, u))
        tfs = [t for t in timeframes if not client.timeframes() or t in client.timeframes()]
        report["exchanges"][ex] = {"status": "ok", "resolved": {a: m.symbol for a, m in picked.items()},
                                   "missing_assets": [a for a in assets if a not in picked],
                                   "unsupported_timeframes": [t for t in timeframes if t not in tfs]}
        limit = h["ohlcv_limit"].get(ex, h["ohlcv_limit"]["default"])
        for a, m in picked.items():
            for tf in tfs:
                r = collect_series(client, store, m.symbol, tf, days, limit, budget, now=run_ms)
                store.log(run_ms=run_ms, **{k: v for k, v in r.items() if k != "reject_reasons"})
                report["series"].append(r)
                print(f"{ex:10s} {m.symbol:10s} {tf:3s} +{r['inserted']:6d} rows  req={r['requests']:3d}  {r['status']} {r['detail']}", flush=True)
    report["budget_left"] = budget[0]
    report["coverage"] = coverage(store, cfg)
    report["total_candles"] = store.count_candles()
    return report


def coverage(store: Store, cfg=None) -> list[dict]:
    """Actual stored coverage + quality for every series (what research can honestly use)."""
    out = []
    for r in store.series().itertuples():
        df = store.candles(r.exchange, r.symbol, r.timeframe)
        q = quality.check_series(df, r.timeframe)
        out.append({"exchange": r.exchange, "symbol": r.symbol, "timeframe": r.timeframe, "candles": int(r.n),
                    "first": iso(r.first_ts), "last": iso(r.last_ts), "coverage": q["stats"].get("coverage"),
                    "missing": q["stats"].get("missing"), "warnings": q["warnings"], "ok": q["ok"]})
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--exchanges"); ap.add_argument("--assets"); ap.add_argument("--timeframes")
    ap.add_argument("--days", type=int); ap.add_argument("--max-requests", type=int)
    ap.add_argument("--out", default="results/history"); ap.add_argument("--parquet", action="store_true")
    a = ap.parse_args(argv)
    split = lambda s: [x.strip() for x in s.split(",") if x.strip()] if s else None
    cfg = PC.load(overrides=[("history.max_requests_per_run", a.max_requests)] if a.max_requests else None)
    t0 = time.time()
    rep = run(split(a.exchanges), split(a.assets), split(a.timeframes), a.days, cfg)
    rep["runtime_s"] = round(time.time() - t0, 1)
    if a.parquet:
        st = Store(cfg["storage"]["db_path"])
        rep["parquet"] = st.export_parquet(cfg["storage"]["parquet_dir"])
    write_json(f"{a.out}/coverage.json", rep)
    print(f"total candles stored: {rep['total_candles']}  requests used: {rep['budget_start'] - rep['budget_left']}  runtime {rep['runtime_s']}s")
    return 0 if any(v.get("status") == "ok" for v in rep["exchanges"].values()) else 1


if __name__ == "__main__":
    sys.exit(main())
