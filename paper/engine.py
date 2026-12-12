"""Paper trading on live PUBLIC market data. Simulation only, enforced structurally:
  - this module imports no order-placing code; the only execution path is backtest.broker.SimBroker (book walk);
  - exchange clients are created without credentials (cryptoconn.rest never accepts keys);
  - there is no setting that switches to live trading.
Each strategy runs independently with its own virtual balances, engine, broker and risk manager. Runtime is bounded
(GitHub Actions jobs are not servers); state is saved to results/paper/<strategy>/state.json and restored on the
next run, so a series of manual runs continues the same paper account.
Stop: cancel the workflow (SIGTERM -> state saved), set paper.halt=true, create results/paper/STOP, or a risk halt."""
from __future__ import annotations

import asyncio
import os
import signal

from backtest import metrics as M
from backtest.broker import SimBroker
from backtest.engine import Engine
from backtest.portfolio import Portfolio, base_quote, dump, load
from core.util import iso, now_ms, read_json, tf_ms, write_json
from cryptoconn import config as XC
from cryptoconn.rest import get_client
from marketdata.capture import plan
from marketdata.live import LiveMarketData
from marketdata.universe import taker_fee_bps
from risk.manager import Limits, RiskManager
from statarb.strategy import PairParams, PairsStrategy
from xarb.opportunity import Params
from xarb.strategy import XArbStrategy, prefunded_portfolio, venue_meta

STATE_DIR = os.path.join(os.environ.get("RESULTS_DIR", "results"), "paper")


class Slot:
    """One independently-running paper strategy."""

    def __init__(self, name, strategy, broker, risk, symbols: dict, portfolio=None, bar_ms=None):
        self.name, self.strategy, self.broker, self.risk, self.symbols = name, strategy, broker, risk, symbols
        self.pf, self.bar_ms, self.engine = portfolio, bar_ms, None
        self.history = []
        self.bars_seen: dict[tuple, int] = {}

    def start(self, pf):
        self.pf = pf
        self.engine = Engine(self.strategy, self.broker, pf, self.risk, bar_ms=self.bar_ms, record_every_ms=10_000)


def _state_path(name):
    return os.path.join(STATE_DIR, name.replace(":", "_").replace("/", "-"), "state.json")


class PaperRunner:
    def __init__(self, cfg, strategies=None, minutes=None, capital=None, exchanges=None, assets=None, client_factory=None,
                 allow_unvalidated=False, live_factory=None):
        self.cfg = cfg
        self.strats = strategies or cfg["paper"]["strategies"]
        self.minutes = minutes or cfg["paper"]["minutes"]
        self.capital = capital or cfg["paper"]["capital"]
        self.exchanges = exchanges or cfg["universe"]["exchanges"]
        self.assets = assets or cfg["universe"]["assets"][:4]
        self.cf = client_factory or (lambda ex: get_client(ex))
        self.allow_unvalidated = allow_unvalidated
        self.live_factory = live_factory
        self.slots: list[Slot] = []
        self.notes: list[str] = []
        self.started = now_ms()
        self.stop_reason = None

    # ---- setup -------------------------------------------------------------------------
    def _risk(self):
        r = RiskManager(Limits.from_cfg(self.cfg["risk"]))
        if self.cfg["paper"]["halt"]:
            r.halt("config paper.halt=true")
        return r

    def setup_xarb(self):
        sym, groups, fails = plan(self.exchanges, self.assets, self.cf)
        if fails:
            self.notes.append(f"xarb: exchanges unavailable: {fails}")
        if not groups:
            self.notes.append("xarb: no instrument listed on >= 2 reachable exchanges with the same base and quote")
            return
        quote = max({k.split('/')[1].split(':')[0] for k in groups}, key=lambda q: sum(k.split('/')[1].startswith(q) for k in groups))
        groups = {k: v for k, v in groups.items() if k.split("/")[1].split(":")[0] == quote}
        lat = self.cfg["execution"]["latency_ms"]
        gm = {}
        for g, venues in groups.items():
            gm[g] = {}
            for ex, m in venues.items():
                fee, src = taker_fee_bps(ex, m, self.cfg["fees"])
                gm[g][ex] = venue_meta(ex, m.symbol, {"amount_precision": m.amount_precision, "precision_mode": m.precision_mode,
                                                      "min_amount": m.min_amount, "min_cost": m.min_cost}, fee, src, lat)
        xc = self.cfg["xarb"]
        p = Params(max_notional=xc["max_notional_quote"], min_net_edge_bps=xc["min_net_edge_bps"], slippage_buffer_bps=self.cfg["execution"]["slippage_buffer_bps"],
                   latency_vol_bps_per_sqrt_s=xc["latency_vol_bps_per_sqrt_s"], max_age_ms=self.cfg["risk"]["max_data_age_ms"])
        fees = {ex: v["taker_bps"] for g in gm.values() for ex, v in g.items()}
        br = SimBroker(fees, latency_ms=lat, max_wait_ms=self.cfg["execution"]["max_book_wait_ms"])
        symbols = {}
        for g in gm.values():
            for ex, v in g.items():
                symbols.setdefault(ex, set()).add(v["symbol"])
        slot = Slot("xarb", XArbStrategy(gm, p), br, self._risk(), symbols)
        slot.quote = quote
        self.slots.append(slot)

    def setup_statarb(self):
        best = self._validated_statarb()
        if best is None:
            return
        P = PairParams.from_dict({**self.cfg["statarb"], **best["params"]})
        ex, (y, x), tf = best["exchange"], best["pair"], best["timeframe"]
        client = self.cf(ex)
        fee, _ = taker_fee_bps(ex, client.ex.markets.get(y) if getattr(client.ex, "markets", None) else None, self.cfg["fees"])
        br = SimBroker({ex: fee}, latency_ms=self.cfg["execution"]["latency_ms"], max_wait_ms=self.cfg["execution"]["max_book_wait_ms"], tf_ms=tf_ms(tf))
        st = PairsStrategy(ex, y, x, P, static_fit=best.get("static_fit"), name=f"statarb:{ex}:{y}~{x}", trade_from=now_ms())
        slot = Slot(st.name, st, br, self._risk(), {ex: {y, x}}, bar_ms=tf_ms(tf))
        slot.quote, slot.tf, slot.client = base_quote(y)[1], tf, client
        slot.validated = best.get("validated", False)
        self.slots.append(slot)

    def _validated_statarb(self):
        """Spec rule: only strategies that passed research progress to paper trading (override is labelled)."""
        root = os.path.dirname(STATE_DIR)
        idx = read_json(os.path.join(root, "research", "index.json"), {"items": []})
        fallback = None
        for it in idx["items"]:
            if it.get("family") != "statarb":
                continue
            rep = read_json(os.path.join(root, "research", f"{it['id']}.json"), {})
            for s in rep.get("strategies", []):
                cand = {"exchange": s["exchange"], "pair": s["pair"], "timeframe": s["timeframe"], "params": s["params"],
                        "static_fit": s.get("static_fit"), "research_id": it["id"], "validated": s["verdict"].startswith("PASS")}
                if cand["validated"]:
                    return cand
                fallback = fallback or cand
        if fallback and self.allow_unvalidated:
            self.notes.append(f"statarb: running UNVALIDATED candidate from {fallback['research_id']} (allow_unvalidated); not a recommendation")
            return fallback
        self.notes.append("statarb: no research-validated strategy found; not started (run research first, or allow_unvalidated)")
        return None

    def _restore_or_init(self, slot, books):
        st = read_json(_state_path(slot.name))
        if st and st.get("portfolio"):
            pf = load(st["portfolio"])
            slot.history = st.get("equity_history", [])
            ss = st.get("strategy") or {}
            if isinstance(slot.strategy, PairsStrategy) and ss.get("trade_id"):
                s = slot.strategy
                s.pos, s.trade_id, s.target, s.bars_held, s.n = ss["pos"], ss["trade_id"], ss.get("target", {}), ss.get("bars_held", 0), ss.get("n", 0)
            if isinstance(slot.strategy, XArbStrategy):
                slot.strategy.n = ss.get("n", 0)
            self.notes.append(f"{slot.name}: resumed saved paper account (equity history {len(slot.history)} points)")
            return pf
        if isinstance(slot.strategy, XArbStrategy):
            first = {(ob.exchange, base_quote(ob.symbol)[0]): (ob.bids[0][0] + ob.asks[0][0]) / 2 for ob in books.values()}
            exs = sorted({ex for g in slot.strategy.groups.values() for ex in g})
            return prefunded_portfolio(self.capital, slot.quote, exs, first, self.cfg["xarb"]["inventory_split"])
        ex = next(iter(slot.symbols))
        return Portfolio(slot.quote, {ex: self.capital}, allow_short=slot.strategy.p.allow_short,
                         short_cost_bps_per_day=self.cfg["statarb"]["short_cost_bps_per_day"])

    # ---- running -----------------------------------------------------------------------
    async def _warm_statarb(self, slot):
        n = slot.strategy.p.lookback * 2 + 5
        ex = next(iter(slot.symbols))
        y, x = slot.strategy.y, slot.strategy.x
        cy = await asyncio.to_thread(slot.client.ohlcv, y, slot.tf, min(n, 1000))
        cx = await asyncio.to_thread(slot.client.ohlcv, x, slot.tf, min(n, 1000))
        slot.strategy.warming = True
        try:
            self._feed_bars(slot, ex, cy, cx)
        finally:
            slot.strategy.warming = False

    def _feed_bars(self, slot, ex, cy, cx):
        now = now_ms()
        by = {c.ts_ms: c for c in cy if c.ts_ms + slot.bar_ms <= now}     # completed candles only
        bx = {c.ts_ms: c for c in cx if c.ts_ms + slot.bar_ms <= now}
        for ts in sorted(set(by) & set(bx)):
            if ts <= slot.bars_seen.get((ex, "pair"), -1):
                continue
            slot.bars_seen[(ex, "pair")] = ts
            bars = [(ex, slot.strategy.y, (ts, by[ts].open, by[ts].high, by[ts].low, by[ts].close, by[ts].volume)),
                    (ex, slot.strategy.x, (ts, bx[ts].open, bx[ts].high, bx[ts].low, bx[ts].close, bx[ts].volume))]
            e = slot.engine
            step_ts = ts if e.now is None else max(ts, e.now - slot.bar_ms)
            e.step(step_ts, bars=bars)

    async def tick(self, live):
        now = now_ms()
        books = live.books()
        if os.path.exists(os.path.join(STATE_DIR, "STOP")):
            self.stop_reason = "STOP file present"
            live.stop()
        for slot in self.slots:
            mine = [ob for (ex, s), ob in books.items() if s in slot.symbols.get(ex, ())]
            if slot.engine is None:
                if isinstance(slot.strategy, XArbStrategy) and len({ob.exchange for ob in mine}) < 2:
                    continue                                    # wait for books before sizing pre-funded inventory
                slot.start(self._restore_or_init(slot, {(ob.exchange, ob.symbol): ob for ob in mine}))
                if isinstance(slot.strategy, PairsStrategy):
                    await self._warm_statarb(slot)
            if isinstance(slot.strategy, PairsStrategy) and now - getattr(slot, "last_poll", 0) >= 60_000:
                slot.last_poll = now
                ex = next(iter(slot.symbols))
                try:
                    cy = await asyncio.to_thread(slot.client.ohlcv, slot.strategy.y, slot.tf, 3)
                    cx = await asyncio.to_thread(slot.client.ohlcv, slot.strategy.x, slot.tf, 3)
                    self._feed_bars(slot, ex, cy, cx)
                except Exception as e:
                    self.notes.append(f"{slot.name}: candle poll failed {type(e).__name__}")
            if mine:
                slot.engine.step(max(now, slot.engine.now or 0), books=mine)
        if now - getattr(self, "_last_save", 0) >= 60_000:
            self._last_save = now
            self.save(live)

    def save(self, live=None, final=False):
        out = {}
        for slot in self.slots:
            if slot.engine is None:
                continue
            e, pf = slot.engine, slot.pf
            hist = (slot.history + [list(c) for c in e.curve])[-5000:]
            m = M.summarize(e.curve or [(now_ms(), pf.equity(), 0, 0)], pf.closed, pf.initial, fees=pf.fees, slippage=pf.slippage,
                            financing=pf.financing, rejected=e.rejected, partials=e.partials, events=e.events)
            ex = pf.exposure()
            unreal = sum(v * (pf.price(exn, a) or 0) for (exn, a), v in pf.bal.items() if a != pf.quote and v) if isinstance(slot.strategy, PairsStrategy) else None
            st = {"name": slot.name, "mode": "PAPER (simulated fills on live public data; no real orders)", "updated": iso(now_ms()),
                  "running": not final, "validated": getattr(slot, "validated", None), "capital": pf.initial, "equity": pf.equity(),
                  "realized_pnl": sum(t["net_pnl"] for t in pf.closed), "unrealized_pnl": unreal,
                  "metrics": m, "exposure": ex, "balances": [[exn, a, v] for (exn, a), v in pf.bal.items() if abs(v) > 1e-12],
                  "open_positions": {k: {"legs": dict(t["legs"]), "open_ts": t["open_ts"], "fees": t["fees"]} for k, t in pf.trades.items()},
                  "pending_orders": [vars(o) for o in e.pending], "trades": pf.closed[-200:], "rejected": e.rejected[-100:],
                  "risk": slot.risk.summary(), "portfolio": dump(pf), "equity_history": M.downsample(hist, 2000),
                  "strategy": slot.strategy.state() if hasattr(slot.strategy, "state") else {"n": slot.strategy.n, **slot.strategy.stats()}}
            if isinstance(slot.strategy, XArbStrategy):
                st["opportunities"] = slot.strategy.opps[-100:]
            write_json(_state_path(slot.name), st)
            out[slot.name] = {k: st[k] for k in ("equity", "realized_pnl", "running", "updated")}
        idx = {"updated": iso(now_ms()), "started": iso(self.started), "minutes": self.minutes, "notes": self.notes[-50:],
               "stop_reason": self.stop_reason, "slots": out, "health": live.health() if live else None, "final": final}
        write_json(os.path.join(STATE_DIR, "index.json"), idx)
        return idx

    def run(self) -> dict:
        if "xarb" in self.strats:
            self.setup_xarb()
        if "statarb" in self.strats:
            self.setup_statarb()
        if not self.slots:
            return self.save(final=True)
        syms = {}
        for s in self.slots:
            for ex, ss in s.symbols.items():
                syms.setdefault(ex, set()).update(ss)
        live = (self.live_factory or (lambda sy: LiveMarketData(sy, xcfg=XC.load(only=list(sy)), poll_s=self.cfg["paper"]["poll_s"],
                                                                 max_age_ms=self.cfg["risk"]["max_data_age_ms"])))({k: sorted(v) for k, v in syms.items()})

        def _sig(*_):
            self.stop_reason = "signal (workflow cancelled or runtime limit)"
            live.stop()
        for s in (signal.SIGTERM, signal.SIGINT):
            try:
                signal.signal(s, _sig)
            except ValueError:
                pass                                            # not main thread (tests)
        asyncio.run(live.run(self.minutes * 60, on_tick=self.tick, tick_s=max(2.0, min(self.cfg["paper"]["poll_s"], 10))))
        self.stop_reason = self.stop_reason or "runtime reached"
        return self.save(live, final=True)


def main(argv=None):
    import argparse
    from core import config as PC
    ap = argparse.ArgumentParser()
    ap.add_argument("--strategies"); ap.add_argument("--minutes", type=float); ap.add_argument("--capital", type=float)
    ap.add_argument("--exchanges"); ap.add_argument("--assets"); ap.add_argument("--allow-unvalidated", action="store_true")
    ap.add_argument("--reset", action="store_true", help="discard saved paper accounts before starting")
    ap.add_argument("--set", action="append", default=[])
    a = ap.parse_args(argv)
    if a.minutes is not None and not 0 < a.minutes <= 340:
        ap.error("--minutes must be in (0, 340]: runs are bounded (GitHub Actions job limit)")
    cfg = PC.load(overrides=a.set)
    split = lambda s: [x.strip() for x in s.split(",") if x.strip()] if s else None
    if a.reset and os.path.isdir(STATE_DIR):
        import shutil
        shutil.rmtree(STATE_DIR)
    r = PaperRunner(cfg, split(a.strategies), a.minutes, a.capital, split(a.exchanges), split(a.assets), allow_unvalidated=a.allow_unvalidated).run()
    print({k: v for k, v in r.items() if k != "health"})
    return 0 if r.get("slots") else 1


if __name__ == "__main__":
    import sys
    sys.exit(main())
