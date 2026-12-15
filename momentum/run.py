"""Consensus Momentum v6 paper forward test and port validation, on OKX USDT perpetuals (public data, no keys).

  python -m momentum.run forward  --through 2026-12-14 [--start 2026-12-14] [--capital 1000]
      Replays every completed 4h candle not yet processed, up to the end of --through (UTC), and updates the paper
      ledger in results/forward/cm6/state.json. Re-running the same date changes nothing (idempotent).
  python -m momentum.run validate --start 2026-01-01 --end 2026-12-12 [--capital 10000]
      Historical run with the Pine backtest's settings (fill at close, 0.05% fee, qty step 0.001, no slippage, no
      funding) to compare with the spec's results table.
Paper simulation only: nothing here can place an order."""
from __future__ import annotations

import argparse
import dataclasses as dc
import datetime as dt
import os

import pandas as pd

from core.util import iso, now_ms, read_json, write_json
from reporting.results import ROOT, save

from .cm6 import TF_MS, Account, Params, run, signals, stats

EXCHANGE = "okx"
COINS = ["BTC", "ETH", "SOL", "XRP"]
WARMUP_BARS = 3600                    # spec needs ~3300 completed 4h bars before the first valid signal
STATE = os.path.join(ROOT, "forward", "cm6", "state.json")
FORWARD = dict(slippage_bps=2.0)      # fee 0.05% = OKX regular taker for USDT swaps; funding applied separately


def day_ms(d: str) -> int:
    return int(dt.datetime.strptime(d, "%Y-%m-%d").replace(tzinfo=dt.timezone.utc).timestamp() * 1000)


def symbol(coin):
    return f"{coin}/USDT:USDT"


def fetch_candles(client, sym, since_ms, until_ms) -> tuple[pd.DataFrame, list]:
    """Completed 4h candles with open time in [since_ms, until_ms), paged forwards (OKX returns at most 100)."""
    rows, since = {}, since_ms
    while since < until_ms:
        batch = client._call("fetchOHLCV", client.ex.fetch_ohlcv, sym, "4h", since, 100)
        batch = [b for b in batch if b[0] >= since]
        if not batch:
            break
        for b in batch:
            rows[int(b[0])] = b
        nxt = int(batch[-1][0]) + TF_MS
        if nxt <= since:
            break
        since = nxt
    now = now_ms()
    df = pd.DataFrame([r[:6] for k, r in sorted(rows.items()) if k < until_ms and k + TF_MS <= now],
                      columns=["ts", "open", "high", "low", "close", "volume"])
    gaps = [[iso(int(a) + TF_MS), iso(int(b))] for a, b in zip(df.ts[:-1], df.ts[1:]) if b - a != TF_MS]
    return df, gaps


def fetch_funding(client, sym, since_ms) -> tuple[list, bool]:
    """Settled funding (ts, rate) since since_ms. OKX's public history covers about the last 3 months."""
    r = client._call("fetchFundingRateHistory", client.ex.fetch_funding_rate_history, sym, None, 100)
    ev = sorted((int(x["timestamp"]), float(x["fundingRate"])) for x in r if x.get("fundingRate") is not None)
    complete = bool(ev) and ev[0][0] <= since_ms
    return [e for e in ev if e[0] > since_ms], complete


def lot(client, sym) -> tuple[float, float]:
    m = client.ex.market(sym)
    cs = float(m.get("contractSize") or 1)
    step = float(m["precision"]["amount"] or 1) * cs
    mn = float((m.get("limits", {}).get("amount", {}) or {}).get("min") or 0) * cs
    return step, mn


def _client():
    from cryptoconn.rest import get_client
    c = get_client(EXCHANGE)
    c.load_markets()
    return c


def forward(through: str, start: str | None = None, capital: float = 1000.0, coins=None, client=None) -> dict:
    state = read_json(STATE, None)
    end = day_ms(through) + 86_400_000
    if state is None:
        coins = coins or COINS
        start = start or through
        state = {"strategy": "Consensus Momentum v6 (4h)", "spec": "strategies/CONSENSUS_MOMENTUM_V6_STRATEGY.md",
                 "exchange": EXCHANGE, "mode": "PAPER (simulated fills at candle close on public data; no orders)",
                 "started": start, "capital": capital, "allocation": "equal slice per coin",
                 "coins": {c: {"account": dc.asdict(Account(cash=capital / len(coins))), "last_close_ts": day_ms(start)}
                           for c in coins},
                 "daily": []}
    client = client or _client()
    report = {"through": through, "coins": {}, "warnings": []}
    new_coins = {}
    for coin, cs in state["coins"].items():
        sym = symbol(coin)
        step_, mn = lot(client, sym)
        p = Params(qty_step=step_, min_qty=mn, **FORWARD)
        frm = cs["last_close_ts"]
        if frm >= end:
            report["coins"][coin] = {"note": "already processed", "rows": [], "trades": []}
            new_coins[coin] = cs
            continue
        df, gaps = fetch_candles(client, sym, frm - WARMUP_BARS * TF_MS, end - TF_MS + 1)
        fund, complete = fetch_funding(client, sym, frm)
        if not complete:
            report["warnings"].append(f"{coin}: funding history may not cover the whole period")
        if gaps:
            report["warnings"].append(f"{coin}: missing candles {gaps[:5]}")
        sig = signals(df)
        acct = Account(**cs["account"])
        trades, rows, curve = run(sig, acct, p, frm, end, fund)
        last = rows[-1]["close_ts"] if rows else frm
        if rows and any(r["action"] == "warming_up" for r in rows):
            report["warnings"].append(f"{coin}: not enough history for valid signals on some candles (no trades on them)")
        report["coins"][coin] = {"symbol": sym, "qty_step": step_, "rows": [{**r, "open": iso(r["open_ts"]), "close_time": iso(r["close_ts"])} for r in rows],
                                 "trades": [{**t, "entry_time": iso(t["entry_ts"]), "exit_time": iso(t["exit_ts"])} for t in trades],
                                 "equity": curve[-1][1] if curve else cs.get("last_equity", acct.cash),
                                 "position": {"side": "long" if acct.qty > 0 else "short" if acct.qty < 0 else "flat",
                                              "qty": abs(acct.qty), "entry_px": acct.entry_px,
                                              "entry_time": iso(acct.entry_ts) if acct.entry_ts else None,
                                              "mark_px": rows[-1]["close"] if rows else None},
                                 "fees_total": acct.fees, "funding_total": acct.funding}
        new_coins[coin] = {"account": dc.asdict(acct), "last_close_ts": last, "last_equity": curve[-1][1] if curve else cs.get("last_equity", acct.cash)}
    state["coins"] = new_coins            # written only after every coin succeeded (all-or-nothing)
    total = sum(c.get("last_equity", c["account"]["cash"]) for c in new_coins.values())
    report.update(total_equity=total, capital=state["capital"], total_return=total / state["capital"] - 1)
    state["daily"] = [d for d in state["daily"] if d["date"] != through] + [{"date": through, "equity": total}]
    state["updated"] = iso(now_ms())
    write_json(STATE, state)
    save("forward", {**report, "data_mode": "public OKX USDT-perp 4h candles + funding"}, rid=f"cm6-{through}",
         summary_keys=("through", "total_equity", "total_return"))
    return report


def validate(start: str, end: str, capital=10000.0, coins=None, client=None) -> dict:
    client = client or _client()
    s, e = day_ms(start), day_ms(end) + 86_400_000
    out = {"start": start, "end": end, "capital_per_coin": capital, "settings": "Pine backtest settings (fill at close, "
           "0.05% fee, qty step 0.001, no slippage, no funding)", "exchange": EXCHANGE, "coins": {}}
    for coin in coins or COINS:
        df, gaps = fetch_candles(client, symbol(coin), s - WARMUP_BARS * TF_MS, e)
        sig = signals(df)
        acct = Account(cash=capital)
        trades, rows, curve = run(sig, acct, Params(), s, e)
        st = stats(trades, curve, capital)
        st["warming_candles"] = sum(r["action"] == "warming_up" for r in rows)
        st["first_candle"] = iso(int(df.ts.iloc[0])) if len(df) else None
        st["gaps"] = gaps[:10]
        out["coins"][coin] = {**st, "trades_list": [{**t, "entry_time": iso(t["entry_ts"]), "exit_time": iso(t["exit_ts"])} for t in trades]}
    save("forward_validation", out, rid=f"cm6-validate-{start}-{end}")
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("forward")
    f.add_argument("--through", help="UTC date to process up to (default: yesterday)")
    f.add_argument("--start"); f.add_argument("--capital", type=float, default=1000.0)
    v = sub.add_parser("validate")
    v.add_argument("--start", required=True); v.add_argument("--end", required=True)
    v.add_argument("--capital", type=float, default=10000.0); v.add_argument("--coins")
    a = ap.parse_args(argv)
    if a.cmd == "forward":
        through = a.through or (dt.datetime.now(dt.timezone.utc).date() - dt.timedelta(days=1)).isoformat()
        r = forward(through, a.start, a.capital)
        print(f"through {through}: total equity {r['total_equity']:.2f} ({r['total_return']:+.2%})")
        for c, d in r["coins"].items():
            acts = [f"{x['close_time']} {x['action']}" for x in d["rows"] if x["action"] and x["action"] != "warming_up"]
            print(f"  {c}: equity {d.get('equity')}, position {d.get('position', {}).get('side')}, actions {acts}")
        for w in r["warnings"]:
            print("  WARNING", w)
    else:
        r = validate(a.start, a.end, a.capital, a.coins.split(",") if a.coins else None)
        for c, d in r["coins"].items():
            print(f"{c}: return {d['return']:+.1%} trades {d['trades']} win {d['win_rate'] or 0:.0%} maxDD {d['max_drawdown']:.1%} "
                  f"warming {d['warming_candles']} first {d['first_candle']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
