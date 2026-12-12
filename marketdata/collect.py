"""Collection CLI. One strategy per run; datasets land in data/<strategy>/ only.
  python -m marketdata.collect --strategy statarb|xarb [--dry-run] [--refresh] [--daily-budget N]
The API key is read from TWELVE_DATA_API_KEY (never printed). --dry-run needs no key and no network."""
from __future__ import annotations

import argparse
import dataclasses as dc
import json
import logging
import os
import sys
from datetime import datetime, timedelta, timezone

import pandas as pd

from . import errors as E
from . import quality
from .quota import CreditLedger
from .store import DatasetStore, STRATEGIES

log = logging.getLogger("marketdata.collect")
OVERLAP_DAYS = 14


@dc.dataclass
class Job:
    kind: str                 # daily | intraday
    symbol: str
    mic: str | None = None
    interval: str = "1day"
    pages: int = 1
    ctype: str = "stock"      # stock | fx
    ident: str = ""

    @property
    def cost(self):
        return 1 if self.kind == "daily" else self.pages

    def key(self, adjust):
        return (self.kind, self.symbol, self.mic, None, self.interval, adjust)


def load_config(path, strategy):
    cfg = json.load(open(path))
    if cfg.get("strategy") != strategy:
        raise ValueError(f"{path} is a {cfg.get('strategy')!r} config; refusing to run it as {strategy!r}")
    return cfg


def build_jobs(cfg) -> list[Job]:
    jobs = []
    if cfg["strategy"] == "statarb":
        jobs += [Job("daily", s) for s in cfg.get("daily", [])]
        for blk in cfg.get("intraday", []):
            jobs += [Job("intraday", s, interval=blk["interval"], pages=blk.get("max_pages", 1)) for s in blk["symbols"]]
    else:
        ins = cfg.get("instruments", [])
        for i in ins:
            if cfg.get("daily", True):
                jobs.append(Job("daily", i["symbol"], i.get("mic_code"), ident=i["id"], ctype=i.get("ctype", "stock")))
            for blk in cfg.get("intraday", []):
                jobs.append(Job("intraday", i["symbol"], i.get("mic_code"), blk["interval"], blk.get("max_pages", 1), ident=i["id"]))
        for fx in cfg.get("fx_pairs", []):
            jobs.append(Job("daily", fx, ctype="fx", ident=fx))
            for blk in cfg.get("intraday", []):
                jobs.append(Job("intraday", fx, interval=blk["interval"], pages=blk.get("max_pages", 1), ctype="fx", ident=fx))
    return jobs


class Collector:
    def __init__(self, cfg, store: DatasetStore, client, *, refresh=False, now=None):
        self.cfg, self.store, self.c, self.refresh = cfg, store, client, refresh
        self.adjust = cfg.get("adjust", "all")
        self.now = now or datetime.now(timezone.utc)
        self.rows: list[dict] = []
        self.stop = False                      # set when the daily budget is gone

    def _note(self, job, status, detail="", credits=0):
        self.rows.append({"id": self.store.sid(job.symbol, job.mic), "kind": job.kind, "interval": job.interval,
                          "status": status, "detail": detail})

    def _fresh(self, meta):
        age = self.now - datetime.fromisoformat(meta["retrieved_at"])
        return age < timedelta(hours=self.cfg.get("max_age_hours", 20))

    # ---- availability (verify BEFORE downloading; negative results cached) ----
    def verify(self, jobs):
        todo = []
        for j in jobs:
            sid = self.store.sid(j.symbol, j.mic)
            a = self.store.availability().get(sid)
            if a is None or (not a["available"] and self.refresh):
                todo.append(j) if all(sid != self.store.sid(t.symbol, t.mic) for t in todo) else None
        plain = [j for j in todo if not j.mic and j.ctype == "stock"]
        for i in range(0, len(plain), 8):
            grp = plain[i:i + 8]
            res = self._guard(lambda: self.c.candles_batch([j.symbol for j in grp], "1day", outputsize=1, adjust=self.adjust), len(grp), wrap=True)
            for j in grp:
                self._record_avail(j, res if isinstance(res, E.ProviderError) else (res or {}).get(j.symbol))
        for j in [j for j in todo if j.mic or j.ctype != "stock"]:
            r = self._guard(lambda: self.c.candles(j.symbol, "1day", mic_code=j.mic, outputsize=1, adjust=self.adjust), 1, wrap=True)
            self._record_avail(j, r)

    def _record_avail(self, j, r):
        sid = self.store.sid(j.symbol, j.mic)
        if r is None:
            return                                               # deferred: unknown, do not cache
        if isinstance(r, E.ProviderError):
            if isinstance(r, (E.PlanRestricted, E.SymbolNotFound, E.BadRequest)):
                self.store.set_availability(sid, False, f"{type(r).__name__}: {r}")
            else:
                self._note(j, "failed", f"verify: {type(r).__name__}: {r}")
        else:
            self.store.set_availability(sid, True)

    def _guard(self, fn, cost, wrap=False):
        """Run an API call; map provider errors. wrap=True returns the exception instead of raising."""
        if self.stop or self.c.ledger.remaining < cost:
            self.stop = True
            return None
        try:
            return fn()
        except E.DailyQuotaExceeded:
            self.stop = True
            return None
        except (E.AuthError, E.MissingKeyError):
            raise
        except E.ProviderError as ex:
            if wrap:
                return ex
            raise

    # ---- daily ----
    def daily(self, jobs):
        start_full = (self.now - timedelta(days=int(self.cfg.get("years", 10) * 365.25))).strftime("%Y-%m-%d")
        fresh_new, stale_exist = [], []
        for j in jobs:
            a = self.store.availability().get(self.store.sid(j.symbol, j.mic))
            if a and not a["available"]:
                self._note(j, "unavailable", a["reason"])
                continue
            df, meta = self.store.load(*j.key(self.adjust))
            if df is not None and not self.refresh and self._fresh(meta):
                self._note(j, "cached", f"{meta['n_rows']} rows, retrieved {meta['retrieved_at']}")
            elif df is not None:
                stale_exist.append((j, df, meta))
            else:
                fresh_new.append(j)
        for j in fresh_new:
            self._fetch_full(j, start_full)
        for j, df, meta in stale_exist:
            start = (df.index.max() - timedelta(days=OVERLAP_DAYS)).strftime("%Y-%m-%d")
            c = self._guard(lambda: self.c.candles(j.symbol, "1day", mic_code=j.mic, start=start, adjust=self.adjust), 1, wrap=True)
            if c is None:
                self._note(j, "deferred", "daily credit budget reached")
            elif isinstance(c, E.ProviderError):
                self._note(j, "failed", f"{type(c).__name__}: {c}")
            else:
                merged, adjusted = quality.merge_incremental(df, c.df)
                if adjusted:
                    self._fetch_full(j, start_full, reason="corporate action: overlap closes changed; full re-download")
                else:
                    self._save(j, c, merged, "incremental", f"+{len(merged) - len(df)} rows")

    def _fetch_full(self, j, start, reason=""):
        if j.kind == "daily":
            c = self._guard(lambda: self.c.candles(j.symbol, "1day", mic_code=j.mic, start=start, adjust=self.adjust), 1, wrap=True)
        else:
            c = self._guard(lambda: self.c.intraday_history(j.symbol, j.interval, max_pages=j.pages, mic_code=j.mic, adjust=self.adjust), j.pages, wrap=True)
        if c is None:
            self._note(j, "deferred", "daily credit budget reached")
        elif isinstance(c, E.ProviderError):
            self._note(j, "unavailable" if isinstance(c, (E.PlanRestricted, E.SymbolNotFound)) else "failed", f"{type(c).__name__}: {c}")
        else:
            self._save(j, c, c.df, "refetched_full" if reason else "downloaded", reason)

    def _save(self, j, c, df, status, detail):
        q = quality.check(df, j.interval, kind=j.ctype, exchange_tz=c.exchange_timezone or "America/New_York")
        meta = self.store.save(j.kind, c, df, symbol=j.symbol, mic=j.mic, exchange=None,
                               extra={"quality": {"ok": q["ok"], "hard": q["hard"], "warnings": q["warnings"], "stats": q["stats"]}})
        self._note(j, status, detail or f"{meta['n_rows']} rows {meta['first']} .. {meta['last']}"
                   + ("" if q["ok"] else f" QUALITY-FAIL: {q['hard']}"))

    # ---- intraday ----
    def intraday(self, jobs):
        for j in jobs:
            a = self.store.availability().get(self.store.sid(j.symbol, j.mic))
            if a and not a["available"]:
                self._note(j, "unavailable", a["reason"])
                continue
            df, meta = self.store.load(*j.key(self.adjust))
            if df is not None and not self.refresh and self._fresh(meta):
                self._note(j, "cached", f"{meta['n_rows']} rows")
            elif df is not None:
                start = (df.index.max() - timedelta(days=2)).strftime("%Y-%m-%d %H:%M:%S")
                c = self._guard(lambda: self.c.candles(j.symbol, j.interval, mic_code=j.mic, start=start, adjust=self.adjust), 1, wrap=True)
                if c is None:
                    self._note(j, "deferred", "daily credit budget reached")
                elif isinstance(c, E.ProviderError):
                    self._note(j, "failed", f"{type(c).__name__}: {c}")
                else:
                    merged, adjusted = quality.merge_incremental(df, c.df)
                    if adjusted:
                        self._fetch_full(j, None, reason="adjusted overlap changed; full re-download")
                    else:
                        self._save(j, c, merged, "incremental", f"+{len(merged) - len(df)} rows")
            else:
                self._fetch_full(j, None)


def capabilities(cfg, store, client, stop_check):
    """xarb §6: record what the provider really returns for each venue. Nothing is invented."""
    out = {"probed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "instruments": {}}
    for i in cfg.get("instruments", []):
        entry = {"symbol": i["symbol"], "mic_code": i.get("mic_code")}
        try:
            if stop_check():
                entry["status"] = "deferred"
            else:
                q = client.quote(i["symbol"], mic_code=i.get("mic_code"))
                keys = sorted(q) if isinstance(q, dict) else []
                entry.update(status="ok", quote_fields=keys, bid_ask="bid" in keys and "ask" in keys,
                             exchange_timestamp="timestamp" in keys or "datetime" in keys, is_market_open=q.get("is_market_open"),
                             currency=q.get("currency"), exchange=q.get("exchange"), mic=q.get("mic_code"))
        except E.ProviderError as ex:
            entry.update(status="error", error=f"{type(ex).__name__}: {ex}", bid_ask=False, exchange_timestamp=False)
        entry["order_book_depth"] = False       # no depth endpoint on the REST API used here
        out["instruments"][i["id"]] = entry
    json.dump(out, open(os.path.join(store.base, "capabilities.json"), "w"), indent=1)
    return out


def write_reports(strategy, cfg, store, rows, caps):
    rd = os.path.join(store.base, "reports")
    os.makedirs(rd, exist_ok=True)
    json.dump({"strategy": strategy, "generated": datetime.now(timezone.utc).isoformat(timespec="seconds"), "jobs": rows},
              open(os.path.join(rd, "collection_summary.json"), "w"), indent=1)
    L = [f"# {strategy}: collection summary", "", "| id | kind | interval | status | detail |", "|---|---|---|---|---|"]
    L += [f"| {r['id']} | {r['kind']} | {r['interval']} | {r['status']} | {r['detail']} |" for r in rows]
    # data-quality / missing-data report from stored provenance
    L += ["", "## Data quality (stored datasets)", ""]
    for root, _, files in os.walk(store.base):
        for f in sorted(files):
            if f.endswith(".meta.json"):
                m = json.load(open(os.path.join(root, f)))
                q = m.get("quality", {})
                L.append(f"- **{m['id']} {m['interval']}** rows={m['n_rows']} ok={q.get('ok')} "
                         + "; ".join(q.get("hard", []) + q.get("warnings", [])))
    open(os.path.join(rd, "quality.md"), "w").write("\n".join(L))
    if strategy == "xarb":
        G = ["# xarb: missing market data (rulebook §6)", "",
             "Daily candles and last prices are **not** proof of executable arbitrage. Verdict for this dataset: **data-limited / UNVERIFIED**.", ""]
        for k, v in (caps or {}).get("instruments", {}).items():
            G.append(f"- {k}: status={v.get('status')} bid/ask={v.get('bid_ask')} exchange_timestamp={v.get('exchange_timestamp')} "
                     f"depth={v.get('order_book_depth')} {v.get('error', '')}")
        G += ["", "Still needed: timestamped bid/ask quotes per venue, order-book depth, historical FX at quote timestamps, "
              "verified ISIN / ADR-ratio metadata, exchange holiday calendars. None of these is invented here."]
        unavailable = [r for r in rows if r["status"] == "unavailable"]
        if unavailable:
            G += ["", "Unavailable on the current plan/symbol list:"] + [f"- {r['id']} {r['interval']}: {r['detail']}" for r in unavailable]
        open(os.path.join(rd, "data_gaps.md"), "w").write("\n".join(G))
    return os.path.join(rd, "quality.md")


def run(strategy, cfg, store, client, *, refresh=False, dry_run=False) -> dict:
    jobs = build_jobs(cfg)
    if dry_run:
        rows = []
        for j in jobs:
            df, meta = store.load(*j.key(cfg.get("adjust", "all")))
            rows.append({"id": store.sid(j.symbol, j.mic), "kind": j.kind, "interval": j.interval,
                         "status": "cached" if df is not None else "to-download", "cost": 0 if df is not None else j.cost})
        known = store.availability()
        verify = sum(1 for j in jobs if j.kind == "daily" and cfg.get("verify_first", True) and store.sid(j.symbol, j.mic) not in known)
        probes = len(cfg.get("instruments", [])) if cfg.get("capabilities_probe") else 0
        return {"dry_run": True, "jobs": rows, "estimated_credits": sum(r["cost"] for r in rows) + verify + probes}
    col = Collector(cfg, store, client, refresh=refresh)
    if cfg.get("verify_first", True):
        col.verify([j for j in jobs if j.kind == "daily"])
    col.daily([j for j in jobs if j.kind == "daily"])
    col.intraday([j for j in jobs if j.kind == "intraday"])
    caps = capabilities(cfg, store, client, lambda: col.stop) if strategy == "xarb" and cfg.get("capabilities_probe") else None
    write_reports(strategy, cfg, store, col.rows, caps)
    return {"dry_run": False, "jobs": col.rows, "credits_used_today": client.ledger.used, "credits_remaining": client.ledger.remaining}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--strategy", required=True, choices=STRATEGIES)
    ap.add_argument("--config")
    ap.add_argument("--root", default="data")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--refresh", action="store_true")
    ap.add_argument("--daily-budget", type=int, default=700, help="credits to allow today (Basic plan hard limit 800)")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    cfg = load_config(a.config or f"configs/{a.strategy}_collection.json", a.strategy)
    store = DatasetStore(a.strategy, a.root)
    client = None
    if not a.dry_run:
        from .twelvedata import TwelveDataClient
        try:
            ledger = CreditLedger(os.path.join(store.meta_dir, "usage.json"), daily_budget=a.daily_budget)
            os.makedirs(store.meta_dir, exist_ok=True)
            client = TwelveDataClient(ledger=ledger)
        except E.MissingKeyError as ex:
            print(f"ERROR: {ex}", file=sys.stderr)
            return 2
    try:
        res = run(a.strategy, cfg, store, client, refresh=a.refresh, dry_run=a.dry_run)
    except E.AuthError as ex:
        print(f"ERROR: authentication failed: {ex}", file=sys.stderr)
        return 3
    rows = res["jobs"]
    by = pd.Series([r["status"] for r in rows]).value_counts().to_dict() if rows else {}
    msg = f"{a.strategy}: {by}" + (f" | estimated credits {res['estimated_credits']}" if a.dry_run else f" | credits used today {res['credits_used_today']}, remaining {res['credits_remaining']}")
    print(msg)
    if not a.dry_run and by.get("deferred"):
        print(f"WARNING: {by['deferred']} job(s) deferred: daily credit budget reached. Re-run after 00:00 UTC.", file=sys.stderr)
    summ = os.environ.get("GITHUB_STEP_SUMMARY")
    if summ:
        with open(summ, "a") as f:
            f.write(f"### {a.strategy} collection\n\n{msg}\n\n" + "\n".join(f"- `{r['id']}` {r['interval']}: **{r['status']}** {r['detail'] if 'detail' in r else ''}" for r in rows) + "\n")
    return 1 if by.get("failed") else 0


if __name__ == "__main__":
    sys.exit(main())
