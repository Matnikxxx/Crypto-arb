"""Consensus Momentum v6 port: Pine built-in semantics, causality, trading rules, forward ledger. No network."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from momentum import pine as P
from momentum.cm6 import TF_MS, Account, Params, signals, step


def walk(n, seed=0, drift=0.0):
    r = np.random.default_rng(seed)
    c = 100 * np.exp(np.cumsum(drift + 0.01 * r.standard_normal(n)))
    o = np.r_[c[0], c[:-1]]
    h = np.maximum(o, c) * (1 + 0.003 * r.random(n))
    l = np.minimum(o, c) * (1 - 0.003 * r.random(n))
    return pd.DataFrame({"ts": np.arange(n) * TF_MS, "open": o, "high": h, "low": l, "close": c, "volume": 1 + r.random(n)})


def test_pine_builtins():
    x = np.array([1.0, 2, 3, 4, 2])
    pr = P.percentrank(x, 3)
    assert np.isnan(pr[:3]).all() and pr[3] == 100.0 and pr[4] == pytest.approx(100 / 3)   # current bar excluded
    assert P.stdev(x, 4)[3] == pytest.approx(np.std([1, 2, 3, 4]))                                 # population
    assert P.roc(x, 2)[3] == pytest.approx(100.0)
    assert P.highest(x, 2)[4] == 4 and P.lowest(x, 3)[4] == 2
    assert P.rsi(np.arange(1, 40, dtype=float), 14)[-1] == 100.0
    assert P.rma(np.ones(30) * 5, 10)[9] == 5 and np.isnan(P.rma(np.ones(30), 10)[8])           # SMA seed
    src = np.random.default_rng(1).random(50)
    m = src[-20:].mean()
    assert P.cci(src, 20)[-1] == pytest.approx((src[-1] - m) / (0.015 * np.abs(src[-20:] - m).mean()))
    up = walk(400, drift=0.01)
    dn = walk(400, drift=-0.01)
    assert P.supertrend(*(up[k].to_numpy() for k in ("high", "low", "close")), 3.0, 10)[1][-1] == -1   # -1 = uptrend
    assert P.supertrend(*(dn[k].to_numpy() for k in ("high", "low", "close")), 3.0, 10)[1][-1] == 1


def test_signals_are_causal_and_warm_up():
    df = walk(3700, seed=3)
    full = signals(df)
    assert not full.ready[:3200].any() and full.ready.iloc[-1]          # ~3300 bars of warm-up, as the spec says
    part = signals(df.iloc[:3500])
    cols = ["raw", "r14", "score"]
    pd.testing.assert_frame_equal(full[cols].iloc[:3500], part[cols])   # appending future bars changes nothing


def bar(on=False, short_in=False, short_out=False, close=100.0, ts=0, ready=True):
    return {"ts": ts, "close": close, "on": on, "short_in": short_in, "short_out": short_out, "ready": ready}


def test_rules_long_short_reversal_and_limits():
    p = Params(qty_step=0.001)
    a, tr = Account(cash=1000.0), []
    assert step(a, bar(on=True), p, tr) == "enter_long" and a.qty == pytest.approx(10.0)
    assert step(a, bar(on=True, close=110), p, tr) == ""                    # no adding while on
    assert step(a, bar(close=120, short_in=True), p, tr) == "exit_long" and a.qty == 0   # no short on the exit candle
    assert tr[-1]["net_pnl"] == pytest.approx(10 * 20 - 10 * 100 * 5e-4 - 10 * 120 * 5e-4)
    assert step(a, bar(short_in=True, close=120), p, tr) == "enter_short" and a.qty < 0 and a.in_short
    for i in range(59):
        assert step(a, bar(close=120), p, tr) == ""
    assert step(a, bar(close=120), p, tr) == "cover_short" and tr[-1]["reason"] == "max_60_candles"
    step(a, bar(short_in=True, close=100), p, tr)
    assert step(a, bar(on=True, close=90), p, tr) == "close_short+enter_long" and a.qty > 0 and not a.in_short
    step(a, bar(close=90), p, tr)
    step(a, bar(short_in=True, close=90), p, tr)
    assert step(a, bar(short_out=True, close=80), p, tr) == "cover_short" and tr[-1]["reason"] == "rsi_below_40"
    assert step(a, bar(on=True, ready=False), p, tr) == "warming_up" and a.qty == 0


def test_funding_paid_by_longs_received_by_shorts():
    p = Params(fee_rate=0.0)
    a, tr = Account(cash=1000.0), []
    step(a, bar(on=True), p, tr)
    step(a, bar(on=True), p, tr, funding_events=[(1, 0.001)])
    assert a.funding == pytest.approx(10 * 100 * 0.001) and a.cash == pytest.approx(999.0)
    b = Account(cash=1000.0, qty=-10, entry_px=100, in_short=True)
    step(b, bar(), p, [], funding_events=[(1, 0.001)])
    assert b.cash == pytest.approx(1001.0)


class FakeEx:
    def __init__(self, df):
        self.df = df

    def fetch_ohlcv(self, sym, tf, since, limit):
        d = self.df[self.df.ts >= since].head(limit)
        return d[["ts", "open", "high", "low", "close", "volume"]].values.tolist()

    def fetch_funding_rate_history(self, sym, since, limit):
        return [{"timestamp": int(t), "fundingRate": 0.0001} for t in self.df.ts[-100:]]

    def market(self, sym):
        return {"contractSize": 0.01, "precision": {"amount": 0.1}, "limits": {"amount": {"min": 0.1}}}


class FakeClient:
    def __init__(self, df):
        self.ex = FakeEx(df)

    def _call(self, cap, fn, *a, **k):
        return fn(*a, **k)


@pytest.mark.parametrize("strategy", ["cm6", "s72", "s76", "s77", "s78"])
def test_forward_ledger_is_persistent_and_idempotent(tmp_path, monkeypatch, strategy):
    import datetime as dt

    from momentum import run as R
    from reporting import results
    df = walk(3700 + 12, seed=5, drift=0.001)
    t0 = int(dt.datetime(2026, 12, 1, tzinfo=dt.timezone.utc).timestamp() * 1000)
    df["ts"] = t0 - 3700 * TF_MS + np.arange(len(df)) * TF_MS
    monkeypatch.setattr(results, "ROOT", str(tmp_path))
    monkeypatch.setattr(R, "ROOT", str(tmp_path))
    c = FakeClient(df)
    r1 = R.forward("2026-12-01", capital=1000, coins=["BTC"], client=c, strategy=strategy)
    rows = r1["coins"]["BTC"]["rows"]
    assert len(rows) == 6 and rows[0]["close_time"] == "2026-12-01T04:00:00Z" and rows[-1]["close_time"] == "2026-12-02T00:00:00Z"
    again = R.forward("2026-12-01", client=c, strategy=strategy)
    assert again["coins"]["BTC"]["rows"] == [] and again["total_equity"] == pytest.approx(r1["total_equity"])
    r2 = R.forward("2026-12-02", client=c, strategy=strategy)
    assert len(r2["coins"]["BTC"]["rows"]) == 6 and r2["coins"]["BTC"]["rows"][0]["close_time"] == "2026-12-02T04:00:00Z"
    st = R.read_json(str(tmp_path / "forward" / strategy / "state.json"))
    assert [d["date"] for d in st["daily"]] == ["2026-12-01", "2026-12-02"] and st["capital"] == 1000


# ---- S76 / S77 shared breakout engine ----

from momentum import breakout as B  # noqa: E402


@pytest.mark.parametrize("kind", ["s72", "s76", "s77", "s78"])
def test_breakout_signals_are_causal(kind):
    df = walk(3000, seed=3, drift=0.0005)
    full = B.signals(df, kind)
    part = B.signals(df.iloc[:2700].reset_index(drop=True), kind)
    for col in ("long", "short", "ready", "atr", "vol_rank", "band_up", "band_dn"):
        a, b = full[col].to_numpy()[:2700], part[col].to_numpy()
        assert np.array_equal(a, b, equal_nan=True) if a.dtype.kind == "f" else (a == b).all(), col
    if kind != "s72":
        assert not full.ready[:2300].any() and full.ready[2400:].all()
    else:
        assert not full.ready[:199].any() and full.ready[200:].all()


def test_adx_matches_reference_loop():
    df = walk(400, seed=9)
    h, l, c = (df[x].to_numpy() for x in ("high", "low", "close"))
    n = 14

    def rma(x):                       # reference: Pine rma over a list with a leading None
        out, prev = [None] * len(x), None
        vals = [v for v in x if v is not None]
        first = next(i for i, v in enumerate(x) if v is not None)
        for i in range(first, len(x)):
            if i - first + 1 < n:
                continue
            prev = sum(vals[:n]) / n if prev is None else (prev * (n - 1) + x[i]) / n
            out[i] = prev
        return out
    tr = [None] + [max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1])) for i in range(1, len(c))]
    pdm, mdm = [None], [None]
    for i in range(1, len(c)):
        up, dn = h[i] - h[i - 1], l[i - 1] - l[i]
        pdm.append(up if up > dn and up > 0 else 0.0)
        mdm.append(dn if dn > up and dn > 0 else 0.0)
    t, p, m = rma(tr), rma(pdm), rma(mdm)
    dx = [None if t[i] is None else abs(p[i] - m[i]) / (p[i] + m[i]) for i in range(len(c))]
    ref = [None if v is None else 100 * v for v in rma(dx)]
    got = B.adx(h, l, c, n)
    assert np.isnan(got[2 * n - 2]) and got[2 * n - 1] == pytest.approx(ref[2 * n - 1])
    assert np.allclose(got[2 * n - 1:], np.array(ref[2 * n - 1:], dtype=float))


def _bar(o, h, l, c, a=1.0, long=False, short=False, ready=True, ts=0):
    return {"ts": ts, "open": o, "high": h, "low": l, "close": c, "atr": a, "long": long, "short": short, "ready": ready}


def test_breakout_sizing_stops_trailing_and_reversal():
    p, tr = B.Params(fee_rate=0.0), []
    acct = B.Account(cash=1000.0)
    assert B.step(acct, _bar(100, 101, 99, 100, a=1.0, long=True), p, tr) == "enter_long"
    assert acct.qty == pytest.approx(5.0)                        # 1% of 1000 / (2*1) = 5 < 98% cap 9.8
    assert acct.long_stop == 98 and acct.best_high == 101
    B.step(acct, _bar(100, 106, 100, 105), p, tr)                # trail: max(98, 106-4) = 102
    assert acct.long_stop == 102
    B.step(acct, _bar(104, 105, 103, 104), p, tr)                # best high stays 106: stop unchanged
    assert acct.long_stop == 102
    assert B.step(acct, _bar(103, 103, 101, 102), p, tr) == "stop_long"
    assert tr[-1]["exit_px"] == 102 and tr[-1]["net_pnl"] == pytest.approx(5 * 2) and acct.qty == 0
    acct = B.Account(cash=1000.0)
    B.step(acct, _bar(100, 101, 99, 100, a=0.1, long=True), p, tr)
    assert acct.qty == pytest.approx(9.8)                        # capped at 98% of equity / close
    assert B.step(acct, _bar(97, 98, 96, 97, a=1.0, short=True), p, tr) == "stop_long+enter_short"
    assert tr[-1]["exit_px"] == 97 and tr[-1]["reason"] == "stop_gap_open"   # gapped below 99.8: filled at the open
    assert acct.qty < 0 and acct.short_stop == 99 and acct.best_low == 96
    assert B.step(acct, _bar(96, 97, 95, 96, a=1.0, long=True), p, tr) == "reverse+enter_long"
    assert tr[-1]["side"] == "short" and tr[-1]["exit_px"] == 96 and acct.qty > 0


def test_breakout_no_short_reentry_and_fees():
    p, tr = B.Params(), []
    acct = B.Account(cash=1000.0)
    B.step(acct, _bar(100, 101, 99, 100, short=True), p, tr)
    q = -acct.qty
    assert acct.cash == pytest.approx(1000 - q * 100 * 0.0005)
    assert B.step(acct, _bar(100, 100.5, 99, 100, short=True), p, tr) == ""   # already short: trail, no pyramiding
    assert acct.qty == -q
