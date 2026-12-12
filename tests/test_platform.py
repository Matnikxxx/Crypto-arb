"""Platform tests: deterministic data, no network. Exchange access is mocked everywhere."""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess

import numpy as np
import pandas as pd
import pytest

from backtest import metrics as M
from backtest.broker import SimBroker
from backtest.engine import Engine
from backtest.portfolio import FillRec, Order, Portfolio, dump, load
from backtest.run import run_pairs, run_xarb
from core import config as PC
from cryptoconn.models import OrderBook
from marketdata import quality
from marketdata.collect import collect_series
from marketdata.live import LiveMarketData
from marketdata.store import Store
from marketdata.universe import resolve, resolve_single_quote, taker_fee_bps, cross_exchange_groups
from risk.manager import Limits, RiskManager
from statarb import stats
from statarb.discovery import screen_pairs
from statarb.signals import SpreadModel
from statarb.strategy import PairParams, PairsStrategy
from xarb.fill import round_down, walk
from xarb.opportunity import Params, Venue, evaluate
from xarb.strategy import prefunded_portfolio

from .helpers import H, T0, book, candles, coint_pair, market

NOW = T0 + 10_000


@pytest.fixture
def cfg(tmp_path):
    return PC.load(overrides=[("storage.db_path", str(tmp_path / "m.sqlite")), ("research.workers", 1)])


@pytest.fixture
def store(cfg):
    return Store(cfg["storage"]["db_path"])


# ---------------------------------------------------------------- configuration
def test_config_valid_and_rejects_bad_values():
    cfg = PC.load()
    assert PC.validate(cfg) == []
    bad = json.loads(json.dumps(cfg))
    bad["risk"]["max_drawdown_pct"] = 3
    bad["risk"]["typo_key"] = 1
    errs = PC.validate(bad)
    assert any("typo_key: unknown key" in e for e in errs) and any("max_drawdown_pct: above maximum" in e for e in errs)
    with pytest.raises(PC.ConfigError, match="exit threshold"):
        PC.load(overrides=["statarb.z_exit=3"])


def test_dashboard_validator_matches_python():
    """The dashboard's JS validator and core/config.py must reject the same mistakes."""
    if shutil.which("node") is None:
        pytest.skip("node not installed")
    cfg = PC.load()
    cases = [cfg, {**cfg, "risk": {**cfg["risk"], "max_open_positions": 0}}, {**cfg, "statarb": {**cfg["statarb"], "z_stop": 1.0}},
             {**cfg, "extra": 1}]
    js = ("const {validate}=require('./dashboard/validate.js');const s=require('./configs/schema.json');"
          "const cs=JSON.parse(require('fs').readFileSync(0,'utf8'));console.log(JSON.stringify(cs.map(c=>validate(c,s).length>0)))")
    out = subprocess.run(["node", "-e", js], input=json.dumps(cases), capture_output=True, text=True, check=True).stdout
    assert json.loads(out) == [bool(PC.validate(c)) for c in cases] == [False, True, True, True]


def test_workflows_manual_only_and_no_secrets():
    import yaml
    for f in ("crypto-connectivity", "collect-history", "research", "backtest", "paper-trading", "reports"):
        t = open(f".github/workflows/{f}.yml").read()
        wf = yaml.safe_load(t)
        assert set(wf.get("on") or wf.get(True)) == {"workflow_dispatch"}, f
        assert "secrets." not in t and "schedule" not in t, f


# ---------------------------------------------------------------- storage & quality
def test_store_dedup_incremental_merge_and_parquet(store, tmp_path):
    rows = [(T0 + i * H, 1, 2, 0.5, 1.5, 10) for i in range(5)]
    assert store.insert_candles("okx", "BTC/USDT", "1h", rows) == 5
    assert store.insert_candles("okx", "BTC/USDT", "1h", rows[2:] + [(T0 + 5 * H, 1, 2, 0.5, 1.5, 10)]) == 1   # duplicates ignored
    assert store.last_ts("okx", "BTC/USDT", "1h") == T0 + 5 * H
    store.insert_candles("okx", "ETH/USDT", "1h", [(T0 + i * H + 0, 1, 2, 0.5, 1, 1) for i in range(3)])
    merged = list(store.iter_candles([("okx", "BTC/USDT", "1h"), ("okx", "ETH/USDT", "1h")], batch=2))
    assert [r[0] for r in merged] == sorted(r[0] for r in merged) and len(merged) == 9
    p = store.export_parquet(str(tmp_path / "pq"))
    assert len(pd.read_parquet(p[0])) == 9


def test_validate_rows_rejects_impossible_and_forming_candles():
    rows = [(T0, 10, 11, 9, 10, 1), (T0 + H, 10, 9, 11, 10, 1), (T0 + 2 * H, -1, 1, -2, 1, 1), (T0 + 3 * H + 5, 1, 1, 1, 1, 1),
            (T0, 10, 11, 9, 10, 1), (T0 + 4 * H, 10, 11, 9, 10, -5), (T0 + 9 * H, 10, 11, 9, 10, 1)]
    good, rej = quality.validate_rows(rows, "1h", now=T0 + 9 * H + 10)
    assert [g[0] for g in good] == [T0]
    assert rej == {"ohlc_inconsistent": 1, "nonpositive_price": 1, "misaligned_timestamp": 1, "duplicate_in_batch": 1,
                   "negative_volume": 1, "incomplete_or_future": 1}


def test_check_series_reports_gaps_without_filling():
    idx = pd.to_datetime([T0 + i * H for i in (0, 1, 2, 5, 6)], unit="ms", utc=True)
    df = pd.DataFrame({"open": 1.0, "high": 1.0, "low": 1.0, "close": [1, 1.01, 1.02, 1.0, 1.01], "volume": 1.0}, index=idx)
    r = quality.check_series(df, "1h")
    assert r["stats"]["missing"] == 2 and r["stats"]["gaps"] == 1 and len(df) == 5


def test_book_problems_stale_crossed_unsorted():
    ob = book("a", "BTC/USDT", 100, ts=NOW)
    assert quality.book_problems(ob, 5000, NOW) == []
    assert "stale" in quality.book_problems(ob, 5000, NOW + 6000)
    crossed = OrderBook("a", "X/Y", [(101, 1)], [(100, 1)], NOW, NOW)
    assert "crossed" in quality.book_problems(crossed, 5000, NOW)
    uns = OrderBook("a", "X/Y", [(99, 1), (100, 1)], [(101, 1)], NOW, NOW)
    assert "unsorted" in quality.book_problems(uns, 5000, NOW)


class FakeClient:
    """Mocked exchange client for collector/live tests."""

    def __init__(self, id="okx", candles_per_call=3, total=10, fail_on=None):
        self.id, self.n, self.total, self.fail_on, self.calls = id, candles_per_call, total, fail_on, 0
        self.ex = type("E", (), {"rateLimit": 0, "markets": {"BTC/USDT": {}}, "fetch_ohlcv": self.fetch})()
        self.book_ts = None

    def fetch(self, symbol, tf, since, limit):
        self.calls += 1
        start = max(since, T0)
        return [[t, 1, 2, 0.5, 1.5, 1] for t in range(start, min(start + self.n * H, T0 + self.total * H), H)]

    def _call(self, cap, fn, *a):
        if self.fail_on and self.calls + 1 == self.fail_on:
            from cryptoconn.errors import ConnError
            self.calls += 1
            raise ConnError("rate_limit", "429")
        return fn(*a)

    def load_markets(self):
        return 1

    def order_book(self, sym, depth):
        if self.fail_on == "restricted":
            from cryptoconn.errors import ConnError
            raise ConnError("restricted", "451")
        ts = self.book_ts if self.book_ts is not None else __import__("time").time() * 1000
        return book(self.id, sym, 100, ts=int(ts))


def test_collector_paginates_resumes_and_respects_budget(store):
    c = FakeClient(total=10)
    now = T0 + 10 * H + 1
    r = collect_series(c, store, "BTC/USDT", "1h", 1, 3, [100], now=now)
    assert r["inserted"] == 10 and r["status"] == "ok"
    calls = c.calls
    r2 = collect_series(c, store, "BTC/USDT", "1h", 1, 3, [100], now=now)
    assert r2["inserted"] == 0 and c.calls == calls          # resumes from last stored candle: nothing to fetch
    store2 = Store(store.path + "2")
    r3 = collect_series(FakeClient(total=10), store2, "BTC/USDT", "1h", 1, 3, [2], now=now)
    assert r3["status"] == "budget_exhausted" and r3["inserted"] == 6


def test_collector_records_rate_limit_error(store):
    r = collect_series(FakeClient(fail_on=1), store, "BTC/USDT", "1h", 1, 3, [10], now=T0 + 10 * H + 1)
    assert r["status"] == "rate_limit" and r["inserted"] == 0


# ---------------------------------------------------------------- symbols & fees
def test_resolution_never_substitutes_quote_currency():
    ms = [market("k", "BTC/USD"), market("k", "ETH/USDT"), market("k", "SOL/USDT", active=None)]
    assert {a: m.symbol for a, m in resolve(ms, ["BTC", "ETH", "SOL"], ["USDT"]).items()} == {"ETH": "ETH/USDT"}
    q, got = resolve_single_quote(ms + [market("k", "ETH/USD")], ["BTC", "ETH"], ["USDT", "USD"])
    assert q == "USD" and set(got) == {"BTC", "ETH"}
    g = cross_exchange_groups({"a": [market("a", "BTC/USDT")], "b": [market("b", "BTC/USD")], "c": [market("c", "BTC/USDT")]})
    assert list(g) == ["BTC/USDT:spot"] and set(g["BTC/USDT:spot"]) == {"a", "c"}


def test_fee_source_order():
    f = PC.load()["fees"]
    assert taker_fee_bps("okx", {"taker": 0.001}, f) == (10.0, "ccxt_market")
    assert taker_fee_bps("okx", None, f) == (f["default_taker_bps"], "default")
    f2 = {**f, "overrides_taker_bps": {"okx": 25}}
    assert taker_fee_bps("okx", {"taker": 0.001}, f2) == (25.0, "override")


# ---------------------------------------------------------------- order-book execution
def test_walk_partial_fill_limit_and_slippage():
    asks = [(100, 1), (101, 1), (102, 1)]
    f = walk(asks, "buy", qty=2.5)
    assert f.complete and f.avg == pytest.approx((100 + 101 + 51) / 2.5) and f.slippage_bps > 0
    p = walk(asks, "buy", qty=5)
    assert not p.complete and p.filled == 3 and p.unfilled == 2
    lim = walk(asks, "buy", qty=3, limit=100.5)
    assert lim.filled == 1                            # unmarketable remainder is NOT assumed filled
    q = walk([(100, 1)], "sell", quote=50)
    assert q.filled == pytest.approx(0.5) and q.complete
    assert round_down(0.123456, 0.001) == pytest.approx(0.123) and round_down(0.129, 2, precision_mode=2) == pytest.approx(0.12)


# ---------------------------------------------------------------- cross-exchange opportunities
def _v(ex, ob, fee=10, **kw):
    return Venue(ex, "BTC/USDT", ob, fee, **kw)


def test_gross_spread_is_not_profit():
    a, b = book("a", "BTC/USDT", 100.0, ts=NOW), book("b", "BTC/USDT", 100.15, ts=NOW)    # ~13 bps gross
    r = evaluate(_v("a", a), _v("b", b), Params(max_age_ms=5000, slippage_buffer_bps=0, latency_vol_bps_per_sqrt_s=0), now=NOW)
    assert r["gross_spread_bps"] > 0 and r["net_profit"] < 0 and r["class"] == "D" and r["reason"] == "negative_net_after_costs"


def test_executable_opportunity_and_cost_breakdown():
    a, b = book("a", "BTC/USDT", 100.0, ts=NOW), book("b", "BTC/USDT", 101.0, ts=NOW)
    r = evaluate(_v("a", a), _v("b", b), Params(max_notional=50, max_age_ms=5000), now=NOW)
    assert r["class"] == "A"
    assert r["net_profit"] == pytest.approx(r["gross_profit"] - r["fees"] - r["slippage_buffer"] - r["latency_risk"] - r["transfer_cost"])
    assert r["required_capital"] > r["buy_notional"] and 0 < r["net_roi"] < 0.01


def test_stale_book_never_executable_and_minimums():
    a, b = book("a", "BTC/USDT", 100.0, ts=NOW - 10_000), book("b", "BTC/USDT", 101.0, ts=NOW)
    r = evaluate(_v("a", a), _v("b", b), Params(max_age_ms=5000), now=NOW)
    assert r["class"] == "D" and "buy_book_stale" in r["reason"]
    a2 = book("a", "BTC/USDT", 100.0, ts=NOW)
    r2 = evaluate(_v("a", a2, min_cost=1000), _v("b", b), Params(max_notional=50, max_age_ms=5000), now=NOW)
    assert r2["class"] == "D" and r2["reason"].startswith("below_min_order")


def test_transfer_mode_costs_more_and_is_unverified():
    a, b = book("a", "BTC/USDT", 100.0, ts=NOW, size=5), book("b", "BTC/USDT", 103.0, ts=NOW, size=5)
    pre = evaluate(_v("a", a), _v("b", b), Params(max_notional=200, max_age_ms=5000), now=NOW)
    tr = evaluate(_v("a", a), _v("b", b), Params(max_notional=200, max_age_ms=5000, mode="transfer", transfer_fee_quote=0.5), now=NOW)
    assert tr["transfer_cost"] > 0.5 and tr["net_profit"] < pre["net_profit"] and tr["class"] == "B"


def test_inventory_caps_size():
    a, b = book("a", "BTC/USDT", 100.0, ts=NOW), book("b", "BTC/USDT", 101.0, ts=NOW)
    r = evaluate(_v("a", a), _v("b", b), Params(max_notional=50, max_age_ms=5000), quote_avail=20, base_avail=1, now=NOW)
    assert r["inventory_capped"] and r["buy_notional"] * 1.001 * 1.002 <= 20 + 1e-9
    r0 = evaluate(_v("a", a), _v("b", b), Params(max_age_ms=5000), quote_avail=0, now=NOW)
    assert r0["class"] == "D"


# ---------------------------------------------------------------- broker, engine, look-ahead
def test_candle_broker_fills_next_bar_open_with_participation_cap():
    br = SimBroker({"x": 10}, slippage_bps=10, latency_ms=0, max_participation=0.1, tf_ms=H)
    o = Order(1, "s", "x", "BTC/USDT", "buy", 5.0, T0 + H, "t")
    br.on_bar("x", "BTC/USDT", (T0, 100, 101, 99, 100, 1000))
    assert br.try_fill(o, T0 + H) is None                  # the bar that produced the signal cannot fill it
    br.on_bar("x", "BTC/USDT", (T0 + H, 102, 103, 101, 102, 20))
    f = br.try_fill(o, T0 + 2 * H)
    assert f.price == pytest.approx(102 * 1.001) and f.qty == pytest.approx(2.0)      # 10% of bar volume
    assert f.fee == pytest.approx(2 * 102 * 1.001 * 0.001)


def test_book_broker_waits_for_latency_and_fails_after_max_wait():
    br = SimBroker({"x": 10}, latency_ms=500, max_wait_ms=1000)
    o = Order(1, "s", "x", "BTC/USDT", "buy", 0.1, NOW, "t", ref_price=100)
    br.on_book(book("x", "BTC/USDT", 100, ts=NOW + 100))
    assert br.try_fill(o, NOW + 100) is None               # book seen before latency elapsed: not usable
    br.on_book(book("x", "BTC/USDT", 100, ts=NOW + 600, size=0.05))
    f = br.try_fill(o, NOW + 600)
    assert f.qty == pytest.approx(0.1) and f.slippage > 0
    o2 = Order(2, "s", "x", "BTC/USDT", "buy", 0.1, NOW + 700, "t")
    assert br.try_fill(o2, NOW + 3000) == "failed"


class Peek:
    """Records what the strategy could see at each step."""
    name = "peek"

    def __init__(self):
        self.seen = []

    def on_step(self, ctx):
        b = ctx.bar("x", "BTC/USDT")
        self.seen.append((ctx.now, b[0] if b else None))
        return []


def test_engine_strategy_never_sees_future_bars_and_rejects_disorder():
    s = Peek()
    pf = Portfolio("USDT", {"x": 100})
    e = Engine(s, SimBroker({}, tf_ms=H), pf, bar_ms=H)
    e.run((T0 + i * H, "bar", ("x", "BTC/USDT", (T0 + i * H, 1, 1, 1, 1, 1))) for i in range(5))
    assert all(bar_ts + H == now for now, bar_ts in s.seen)   # decision time = close of the newest delivered bar
    with pytest.raises(ValueError, match="out of order"):
        Engine(Peek(), SimBroker({}), pf).run([(2, "bar", ("x", "BTC/USDT", (2, 1, 1, 1, 1, 1))), (1, "bar", ("x", "BTC/USDT", (1, 1, 1, 1, 1, 1)))])


@pytest.mark.parametrize("method", ["rolling", "expanding", "kalman"])
def test_spread_model_is_causal_prefix_invariant(method):
    _, py, px = coint_pair(400)
    full, pre = SpreadModel("hedge", method, 50), SpreadModel("hedge", method, 50)
    zf = [full.update(a, b) for a, b in zip(py, px)]
    zp = [pre.update(a, b) for a, b in zip(py[:250], px[:250])]
    for a, b in zip(zf[:250], zp):
        assert (a is None and b is None) or (a["z"] == b["z"] and a["spread"] == b["spread"])


def test_spread_types():
    m = SpreadModel("ratio", lookback=10)
    assert m.update(200, 100)["spread"] == 2.0
    m = SpreadModel("log", lookback=10)
    assert m.update(np.e, 1)["spread"] == pytest.approx(1.0)
    with pytest.raises(ValueError):
        SpreadModel("hedge", "static", 10)


# ---------------------------------------------------------------- statistics
def test_cointegration_detected_and_random_walks_rejected():
    _, py, px = coint_pair(1500, seed=4)
    rng = np.random.default_rng(11)
    rw = 100 * np.exp(np.cumsum(rng.normal(0, 0.01, 1500)))
    logp = pd.DataFrame({"Y": np.log(py), "X": np.log(px), "R": np.log(rw)})
    cfg = {**PC.load()["statarb"], "corr_min": -1.0}
    df = screen_pairs(logp, cfg)
    yx = df[(df.a == "Y") & (df.b == "X")].iloc[0]
    assert yx["status"] == "valid" and yx["beta"] == pytest.approx(1.3, abs=0.1) and 5 < yx["half_life"] < 30
    assert (df[df.a.eq("R") | df.b.eq("R")]["status"] == "rejected").all()
    assert stats.half_life(np.log(py) - 1.3 * np.log(px)) == pytest.approx(12, rel=0.5)


# ---------------------------------------------------------------- strategies through the engine
def _pair_store(store, n=2500, seed=3):
    ts, py, px = coint_pair(n, seed=seed)
    store.insert_candles("okx", "ETH/USDT", "1h", candles(ts, py, 5000))
    store.insert_candles("okx", "BTC/USDT", "1h", candles(ts, px, 5000, 1))
    store.upsert_markets([market("okx", "ETH/USDT"), market("okx", "BTC/USDT")])


def test_pairs_backtest_deterministic_and_costed(store, cfg):
    _pair_store(store)
    r1 = run_pairs(store, cfg, "okx", "ETH/USDT", "BTC/USDT", "1h")
    r2 = run_pairs(store, cfg, "okx", "ETH/USDT", "BTC/USDT", "1h")
    m = r1["metrics"]
    assert m == r2["metrics"] and m["trades"] > 5 and m["fees"] > 0
    assert m["gross_pnl"] == pytest.approx(m["net_pnl"] + m["fees"] + m["slippage"] + m["financing"])
    for k in ("win_rate", "profit_factor", "max_drawdown", "sharpe", "sortino", "avg_exposure", "capital_examples"):
        assert k in m
    assert r1["monte_carlo"]["runs"] == cfg["backtest"]["monte_carlo_runs"] and r1["regimes"]
    hi = run_pairs(store, cfg, "okx", "ETH/USDT", "BTC/USDT", "1h", fee_mult=3, light=True)["metrics"]
    assert hi["net_pnl"] < m["net_pnl"]
    with pytest.raises(ValueError, match="quote"):
        run_pairs(store, cfg, "okx", "ETH/USDT", "BTC/USD", "1h")


class Ctx:
    def __init__(self, pf, bars, now):
        self.portfolio, self._bars, self.now, self._pend, self.n = pf, bars, now, [], 0

    def bar(self, ex, s):
        return self._bars.get(s)

    def pending(self, tid=None):
        return []

    def order(self, **kw):
        self.n += 1
        return Order(self.n, "t", submit_ts=self.now, **kw)


def test_pairs_strategy_repairs_partial_leg_then_unwinds():
    p = PairParams(spread_type="log", lookback=20, z_entry=1.0, z_exit=0.0, z_stop=50, max_repair_attempts=1)
    st = PairsStrategy("x", "A/USDT", "B/USDT", p)
    pf = Portfolio("USDT", {"x": 1000}, allow_short=True)
    for i in range(30):
        st.on_step(Ctx(pf, {"A/USDT": (i, 0, 0, 0, 100 + (i % 2), 1), "B/USDT": (i, 0, 0, 0, 100, 1)}, i))
    orders = st.on_step(Ctx(pf, {"A/USDT": (31, 0, 0, 0, 130, 1), "B/USDT": (31, 0, 0, 0, 100, 1)}, 31))
    assert {o.side for o in orders} == {"buy", "sell"} and st.pos == -1
    sell_a = next(o for o in orders if o.symbol == "A/USDT")
    pf.mark("x", "A/USDT", 130); pf.mark("x", "B/USDT", 100)
    pf.apply(FillRec(1, st.trade_id, 32, "x", "A/USDT", "sell", sell_a.qty, 130, 0, 0, sell_a.qty, "book"))   # only one leg filled
    rep = st.on_step(Ctx(pf, {"A/USDT": (32, 0, 0, 0, 130, 1), "B/USDT": (32, 0, 0, 0, 100, 1)}, 32))
    assert len(rep) == 1 and rep[0].symbol == "B/USDT" and rep[0].reason == "residual_repair"
    unwind = st.on_step(Ctx(pf, {"A/USDT": (33, 0, 0, 0, 130, 1), "B/USDT": (33, 0, 0, 0, 100, 1)}, 33))
    assert st.exit_reason[st.trade_id] == "unhedged_leg_unwound" and unwind[0].opening is False and unwind[0].side == "buy"


def test_pairs_strategy_without_shorting_skips():
    st = PairsStrategy("x", "A/USDT", "B/USDT", PairParams(spread_type="log", lookback=20, z_entry=1.0, z_stop=50, allow_short=False))
    pf = Portfolio("USDT", {"x": 1000})
    for i in range(30):
        st.on_step(Ctx(pf, {"A/USDT": (i, 0, 0, 0, 100 + (i % 2), 1), "B/USDT": (i, 0, 0, 0, 100, 1)}, i))
    assert st.on_step(Ctx(pf, {"A/USDT": (40, 0, 0, 0, 130, 1), "B/USDT": (40, 0, 0, 0, 100, 1)}, 40)) == []
    assert st.skipped.get("short_leg_not_allowed")


def _books_store(store, n=300, dev_every=20, dev=0.004):
    store.upsert_markets([market("kraken", "BTC/USD"), market("coinbase", "BTC/USD")])
    mid = 50000.0
    rng = np.random.default_rng(0)
    for i in range(n):
        t = T0 + i * 2000
        mid *= 1 + rng.normal(0, 0.0001)
        d = dev if i % dev_every in (0, 1, 2) else 0.0          # dislocation persists ~3 snapshots
        store.insert_snapshot(book("kraken", "BTC/USD", mid, ts=t))
        store.insert_snapshot(book("coinbase", "BTC/USD", mid * (1 + d), ts=t + 300))
    store.commit()


def test_xarb_backtest_on_recorded_books(store, cfg):
    assert run_xarb(store, cfg)["status"] == "no_data"
    _books_store(store)
    r = run_xarb(store, cfg, latency_ms=200)
    m = r["metrics"]
    assert r["data_mode"] == "recorded_order_books" and m["trades"] >= 1 and m["fees"] > 0
    assert m["arb_net_pnl"] == pytest.approx(sum(t["net_pnl"] for t in r["trades"]))
    assert r["scan"]["classes"].get("A", 0) >= 1 and r["quote"] == "USD"


# ---------------------------------------------------------------- risk
def _pf():
    pf = Portfolio("USDT", {"x": 100, "y": 100})
    pf.mark("x", "BTC/USDT", 100); pf.mark("y", "BTC/USDT", 100)
    pf.bal[("y", "BTC")] = 0.5; pf.bal[("y", "USDT")] -= 50
    return pf


def _o(**kw):
    d = dict(id=1, strategy="s", exchange="x", symbol="BTC/USDT", side="buy", qty=0.1, submit_ts=0, trade_id="t", ref_price=100)
    d.update(kw)
    return Order(**d)


def test_risk_rejects_with_reasons():
    rm = RiskManager(Limits())
    pf = _pf()
    assert rm.check(_o(), pf, 0) == (True, "")
    assert rm.check(_o(meta={"data_age_ms": 9999}), pf, 0)[1].startswith("stale_data")
    assert rm.check(_o(meta={"net_bps": 1}), pf, 0)[1].startswith("below_min_net_profit")
    assert rm.check(_o(meta={"slippage_bps": 99}), pf, 0)[1].startswith("max_slippage")
    assert rm.check(_o(qty=1.5), pf, 0)[1].startswith("max_position_size")
    assert rm.check(_o(side="sell", exchange="x"), pf, 0)[1].startswith("insufficient_BTC")
    assert rm.check(_o(trade_id="new"), pf, 0, open_trades=4)[1].startswith("max_open_positions")
    assert set(rm.rejections) >= {"stale_data", "below_min_net_profit", "max_slippage", "max_position_size", "max_open_positions"}


def test_risk_group_check_sees_hedged_legs():
    rm = RiskManager(Limits(max_asset_exposure_pct=0.3, max_position_pct=1))
    pf = _pf()                                                    # 50 of BTC exposure on 200 equity = 25%
    buy = _o(qty=0.2)
    sell = _o(id=2, exchange="y", side="sell", qty=0.2)
    assert rm.check(buy, pf, 0)[1].startswith("max_asset_exposure")   # alone it would breach
    assert rm.check_group([buy, sell], pf, 0) == (True, "")            # hedged pair adds no net exposure


def test_risk_halts_on_drawdown_and_daily_loss():
    rm = RiskManager(Limits(max_drawdown_pct=0.1, max_daily_loss_pct=0.5))
    pf = Portfolio("USDT", {"x": 100})
    rm.update(pf, 0)
    pf.bal[("x", "USDT")] = 85
    rm.update(pf, 1000)
    assert rm.halted and rm.check(_o(), pf, 0)[1].startswith("halted")
    rm2 = RiskManager(Limits(max_drawdown_pct=0.9, max_daily_loss_pct=0.05))
    pf2 = Portfolio("USDT", {"x": 100}); rm2.update(pf2, 0)
    pf2.bal[("x", "USDT")] = 94; rm2.update(pf2, 1000)
    assert rm2.halted.startswith("max_daily_loss")


def test_engine_allows_exits_while_halted():
    class S:
        name = "s"

        def __init__(self):
            self.k = 0

        def on_step(self, ctx):
            self.k += 1
            return [ctx.order(exchange="x", symbol="BTC/USDT", side="sell", qty=0.1, trade_id="t", opening=False, ref_price=100)] if self.k == 1 else []
    pf = Portfolio("USDT", {"x": 100}); pf.bal[("x", "BTC")] = 0.1
    rm = RiskManager(Limits()); rm.halt("test")
    e = Engine(S(), SimBroker({}), pf, rm)
    e.step(NOW, books=[book("x", "BTC/USDT", 100, ts=NOW)])
    assert e.pending and not e.rejected


# ---------------------------------------------------------------- metrics
def test_metrics_on_known_curve():
    day = 86_400_000
    curve = [(T0 + i * day, 100 + i, 0, 0) for i in range(40)]
    trades = [{"net_pnl": 2, "gross_pnl": 3, "notional": 100, "open_ts": 0, "close_ts": H},
              {"net_pnl": -1, "gross_pnl": -0.5, "notional": 100, "open_ts": 0, "close_ts": H}]
    m = M.summarize(curve, trades, 100, fees=1.5)
    assert m["roi"] == pytest.approx(0.39) and m["max_drawdown"] == 0 and m["trades"] == 2
    assert m["win_rate"] == 0.5 and m["profit_factor"] == 2 and m["reward_risk"] == 2 and m["annualized_return"] is not None
    short = M.summarize(curve[:2], [], 100)
    assert short["sharpe"] is None and short["annualized_return"] is None
    mc = M.monte_carlo(trades * 5, 100, 200)
    assert mc["final_pnl"]["p5"] <= mc["final_pnl"]["p95"]


def test_regimes_use_only_past_data():
    c = pd.Series(np.linspace(100, 200, 100), index=pd.to_datetime([T0 + i * H for i in range(100)], unit="ms", utc=True))
    full, part = M.regimes(c), M.regimes(c.iloc[:60])
    assert (full.iloc[:60] == part).all() and full.iloc[-1].startswith("bull")


# ---------------------------------------------------------------- paper trading & persistence
def test_portfolio_state_roundtrip():
    pf = prefunded_portfolio(100, "USD", ["a", "b"], {("a", "BTC"): 100.0, ("b", "BTC"): 100.0})
    pf.apply(FillRec(1, "t1", 1, "a", "BTC/USD", "buy", 0.1, 100, 0.01, 0, 0.1, "book"))
    pf2 = load(json.loads(json.dumps(dump(pf))))
    assert pf2.equity() == pytest.approx(pf.equity()) and pf2.open_legs("t1") == {"BTC": 0.1}


class FakeLive:
    def __init__(self, books_seq):
        self.seq, self.i, self._stop = books_seq, 0, False

    def books(self):
        return self.seq[min(self.i, len(self.seq) - 1)]

    def health(self):
        return {"kraken": {"source": "test"}}

    def stop(self):
        self._stop = True

    async def run(self, duration_s, on_tick=None, tick_s=1):
        for self.i in range(len(self.seq)):
            if self._stop:
                break
            await on_tick(self)


def test_paper_runner_xarb_trades_saves_and_resumes(tmp_path, monkeypatch, cfg):
    import paper.engine as PE
    monkeypatch.setattr(PE, "STATE_DIR", str(tmp_path / "paper"))
    ms = {"kraken": [market("kraken", "BTC/USD")], "coinbase": [market("coinbase", "BTC/USD")]}
    monkeypatch.setattr(PE, "plan", lambda exs, assets, cf: ({"kraken": ["BTC/USD"], "coinbase": ["BTC/USD"]},
                                                           {"BTC/USD:spot": {e: ms[e][0] for e in ms}}, {}))
    import time as _t

    def seq():
        out = []
        for i in range(8):
            t = int(_t.time() * 1000) + i * 1000
            d = 1.01 if i in (1, 2, 3) else 1.0
            out.append({("kraken", "BTC/USD"): book("kraken", "BTC/USD", 50000, ts=t), ("coinbase", "BTC/USD"): book("coinbase", "BTC/USD", 50000 * d, ts=t + 600)})
        return out
    cfg["execution"]["latency_ms"] = 0
    r = PE.PaperRunner(cfg, ["xarb"], minutes=1, capital=100, live_factory=lambda s: FakeLive(seq())).run()
    st = json.load(open(tmp_path / "paper" / "xarb" / "state.json"))
    assert r["final"] and st["metrics"]["trades"] >= 1 and st["mode"].startswith("PAPER")
    eq1 = st["equity"]
    r2 = PE.PaperRunner(cfg, ["xarb"], minutes=1, live_factory=lambda s: FakeLive(seq()[:1])).run()
    assert any("resumed" in n for n in r2["notes"])
    assert json.load(open(tmp_path / "paper" / "xarb" / "state.json"))["equity"] == pytest.approx(eq1, rel=1e-3)


def test_paper_statarb_requires_validated_research(tmp_path, monkeypatch, cfg):
    import paper.engine as PE
    monkeypatch.setattr(PE, "STATE_DIR", str(tmp_path / "paper"))
    r = PE.PaperRunner(cfg, ["statarb"], minutes=1).run()
    assert not r["slots"] and any("no research-validated" in n for n in r["notes"])


def test_no_live_trading_code_paths():
    """Architecture guard: no module may call order-placing / account / withdrawal endpoints."""
    import pathlib
    import re
    pat = re.compile(r"\b(create_order|create_\w+_order|cancel_order|withdraw|fetch_balance|transfer|private_\w+|apiKey|secret)\s*\(", re.I)
    offenders = [str(p) for p in pathlib.Path(".").glob("*/**/*.py") if "tests" not in p.parts and pat.search(p.read_text())]
    assert offenders == []


# ---------------------------------------------------------------- live market data (mocked)
def test_live_rest_fallback_serves_only_fresh_books():
    c = FakeClient("gate")
    live = LiveMarketData({"gate": ["BTC/USDT"]}, poll_s=0.05, max_age_ms=5000, use_ws=False, client_factory=lambda ex: c)
    asyncio.run(live.run(0.3, tick_s=0.1))
    assert live.book("gate", "BTC/USDT") is not None and live.health()["gate"]["rest_ok"] >= 1
    c.book_ts = 0
    live.rest_books[("gate", "BTC/USDT")] = c.order_book("BTC/USDT", 20)
    assert live.book("gate", "BTC/USDT") is None and live.stats["gate"]["rejected"]["stale"] >= 1


def test_live_stops_polling_restricted_exchange():
    c = FakeClient("bybit", fail_on="restricted")
    live = LiveMarketData({"bybit": ["BTC/USDT"]}, poll_s=0.01, use_ws=False, client_factory=lambda ex: c)
    asyncio.run(live.run(0.2, tick_s=0.05))
    assert live.stats["bybit"]["source"] == "restricted" and live.stats["bybit"]["rest_errors"] == 1


# ---------------------------------------------------------------- research & reporting
def test_statarb_research_end_to_end(store, cfg, tmp_path):
    _pair_store(store, 2500, 3)
    ts, pz, _ = coint_pair(2500, seed=9)
    store.insert_candles("okx", "SOL/USDT", "1h", candles(ts, pz * 3, 5000, 2))
    store.upsert_markets([market("okx", "SOL/USDT")])
    from research import statarb_research as SR
    rep = SR.run(cfg, search="random", n_random=6, workers=1, lock_path=str(tmp_path / "locks.json"))
    assert rep["status"] == "ok" and rep["discovery"]["tested_pairs"] == 3 and len(rep["experiments"]) >= 6
    s = rep["strategies"][0]
    assert set(s["gates"]) >= {"positive_net_test", "cost_sensitivity", "parameter_robustness", "fresh_test_window"}
    assert s["metrics"]["start"] >= rep["splits"]["test"][0].replace("T", " ").replace("Z", "")[:10]
    rep2 = SR.run({**cfg, "research": {**cfg["research"], "statarb_grid": {**cfg["research"]["statarb_grid"], "z_entry": [1.0, 1.5]}}},
                  search="random", n_random=6, workers=1, lock_path=str(tmp_path / "locks.json"))
    if rep2.get("strategies") and [c["params"] for c in rep2["strategies"]] != [c["params"] for c in rep["strategies"]]:
        assert rep2["test_window_reused"]


def test_xarb_indicative_is_labelled_non_executable(store, cfg):
    ts, py, _ = coint_pair(300)
    store.upsert_markets([market("kraken", "BTC/USD"), market("coinbase", "BTC/USD")])
    store.insert_candles("kraken", "BTC/USD", "1h", candles(ts, py))
    store.insert_candles("coinbase", "BTC/USD", "1h", candles(ts, py * 1.001))
    from research import xarb_research as XR
    r = XR.run(cfg)
    assert r["executable"]["status"] == "no_data" and r["verdict"].startswith("UNVERIFIED")
    assert "NOT" in r["indicative"]["label"] or "INDICATIVE" in r["indicative"]["label"]
    assert r["indicative"]["pairs"][0]["median_abs_gap_bps"] == pytest.approx(10, abs=0.5)


def test_results_and_dashboard_build(tmp_path):
    from reporting import build, results
    root = str(tmp_path / "results")
    results.save("backtests", {"family": "statarb", "metrics": {"roi": 0.1}}, rid="bt-1", summary_keys=("family", "metrics.roi"), root=root)
    results.set_status("backtest", "completed", root=root)
    m = build.build(root, str(tmp_path / "site"))
    assert "backtests/bt-1.json" in m["files"] and m["has"]["backtests"]
    assert json.load(open(tmp_path / "results" / "backtests" / "index.json"))["items"][0]["roi"] == 0.1
    for f in ("index.html", "app.js", "validate.js", "style.css", "data/manifest.json", "data/config/schema.json"):
        assert os.path.exists(tmp_path / "site" / f), f
    assert "Static snapshot" in m["notice"]


# ---------------------------------------------------------------- results branch sync (concurrent jobs)
def test_results_sync_merges_and_never_reverts(tmp_path):
    from reporting import results as R
    branch, job = tmp_path / "branch", tmp_path / "job"
    for root in (branch, job):
        R.set_status("connectivity", "completed", root=str(root))
        R.save("backtests", {"x": 1}, rid="bt-old", root=str(root))
        (root / "connectivity").mkdir()
        (root / "connectivity" / "connectivity.json").write_text('{"v": "old"}')
    R.mark_pulled(str(job))
    # another job pushes meanwhile: new backtest, new status, newer connectivity report
    R.save("backtests", {"x": 2}, rid="bt-other", root=str(branch))
    R.set_status("backtest", "completed", root=str(branch))
    (branch / "connectivity" / "connectivity.json").write_text('{"v": "new"}')
    # this job writes its own results
    R.save("research", {"y": 1}, rid="rs-mine", root=str(job))
    R.set_status("research", "completed", root=str(job))
    changed = R.sync(str(job), str(branch))
    assert "connectivity/connectivity.json" not in changed
    assert json.loads((branch / "connectivity" / "connectivity.json").read_text()) == {"v": "new"}
    assert set(json.loads((branch / "status.json").read_text())["jobs"]) == {"connectivity", "backtest", "research"}
    assert {i["id"] for i in json.loads((branch / "backtests" / "index.json").read_text())["items"]} == {"bt-old", "bt-other"}
    assert (branch / "research" / "rs-mine.json").exists() and not (branch / ".pulled").exists()
