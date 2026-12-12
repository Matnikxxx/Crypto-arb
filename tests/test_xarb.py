import dataclasses as dc

import numpy as np
import pandas as pd
import pytest

from xarb import analysis, engine, market, synthetic
from xarb.instruments import Instrument, Rel, relationship
from xarb.market import VenueFees


def test_consume_book_depth_example():
    # rulebook §3.4: asks 100.00x50, 100.10x100 ; bids 100.50x30, 100.40x100 ; trade 100
    f, vw = market.consume(np.array([100.0, 100.1]), np.array([50, 100]), 100, None, "buy")
    assert f == 100 and vw == pytest.approx((50 * 100.0 + 50 * 100.1) / 100)
    f, vw = market.consume(np.array([100.5, 100.4]), np.array([30, 100]), 100, None, "sell")
    assert vw == pytest.approx((30 * 100.5 + 70 * 100.4) / 100)
    f, _ = market.consume(np.array([100.0, 100.1]), np.array([50, 100]), 100, 100.0, "buy")
    assert f == 50                                   # limit stops consumption


def test_adr_rulebook_example():
    und = Instrument("U", "Co", "Co ord", "CO", "XTKS", "XTKS", "JPY", "JP000", ratio=1, tz="Asia/Tokyo", source="x", verified=True, issuer_id="L")
    adr = Instrument("A", "Co", "Co ADR", "COY", "NYSE", "XNYS", "USD", "US000", itype="adr", ratio=2, underlying_isin="JP000", source="x", verified=True, issuer_id="L")
    assert relationship(adr, und) == Rel.ADR
    d = {"instruments": (adr, und), "grid": pd.date_range("2024-01-02 15:00", periods=3, freq="10s", tz="UTC"), "step_s": 10,
         "A": pd.DataFrame({"ask_px1": 20.4, "bid_px1": 20.4, "age_s": 0.0}, index=pd.date_range("2024-01-02 15:00", periods=3, freq="10s", tz="UTC")),
         "fx": pd.Series(0.1, index=pd.date_range("2024-01-02 15:00", periods=3, freq="10s", tz="UTC"))}      # USD per JPY = 1/10
    d["B"] = pd.DataFrame({"ask_px1": 100.0, "bid_px1": 100.0, "age_s": 0.0}, index=d["grid"])
    M = engine.Market(d)
    assert M.askBe[0] == pytest.approx(20.0)        # (2 x 100) / 10 = $20 theoretical ADR value


def test_name_similarity_never_matches():
    a = Instrument("1", "Acme", "Acme Corp", "AC", "NYSE", "XNYS", "USD", "US1", source="s", verified=True)
    b = Instrument("2", "Acme", "Acme Corp", "ACM", "LSE", "XLON", "GBP", "GB2", source="s", verified=True)
    assert relationship(a, b) == Rel.UNVERIFIED
    c = dc.replace(a, isin="US1", verified=False)
    assert relationship(a, c) == Rel.UNVERIFIED


@pytest.fixture(scope="module")
def mk():
    return engine.Market(synthetic.make(n_days=30, seed=3, p_stale=0.0))


def test_classes_and_costs(mk):
    base = engine.XConfig(fees_b=VenueFees(0.45, 0.5, 0, 0, 0, 60), delay_ms_a=10, delay_ms_b=10, limit_slip_bps=10, min_net_bps=6, mode="simultaneous")
    seg = (0, len(mk.idx))
    r1 = engine.run(mk, base, *seg)
    r3 = engine.run(mk, base.replace(cost_mult=3.0), *seg)
    assert analysis.summarize(r3)["net_profit"] < analysis.summarize(r1)["net_profit"]
    assert (r1["episodes"]["class"] == "A").any()
    assert set(r1["episodes"]["class"]) <= set("ABCD")


def test_session_closed_is_invalid(mk):
    # US 09:30-16:00 NY; London closes 15:30 UTC in summer -> bars after that are no-overlap
    M = engine.Market(synthetic.make(n_days=30, seed=3, start="2022-06-01"))
    ep = engine.run(M, engine.XConfig(), 0, len(M.idx))["episodes"]
    assert (ep["reason"] == "no_session_overlap").any()


def test_data_limited_never_class_a():
    d = synthetic.make(n_days=30, seed=3, p_stale=0.0)
    for k in "AB":
        d[k] = d[k][["ask_px1", "ask_sz1", "bid_px1", "bid_sz1", "age_s"]]
    M = engine.Market(d)
    assert M.mode == "top"
    cfg = engine.XConfig(fees_b=VenueFees(0.45, 0.5, 0, 0, 0, 60), delay_ms_a=10, delay_ms_b=10, limit_slip_bps=10, min_net_bps=6)
    ep = engine.run(M, cfg, 0, len(M.idx))["episodes"]
    assert "A" not in set(ep["class"])


def test_unverified_mapping_all_D():
    d = synthetic.make(n_days=10, seed=3)
    d["instruments"] = tuple(dc.replace(i, verified=False, issuer_id="") for i in d["instruments"])
    ep = engine.run(engine.Market(d), engine.XConfig(), 0, 5000)["episodes"]
    assert set(ep["class"]) <= {"D"} and (ep["reason"] == "unverified_mapping").all()


def test_null_not_profitable_and_gate_not_pass():
    d = synthetic.make(n_days=120, seed=5, null=True)
    M = engine.Market(d)
    lab = analysis.Lab(M, log_path="/tmp/xarb_t.jsonl")
    sg = analysis.segments(M)
    res, m = lab.evaluate(engine.XConfig(), sg["test"], log=False)
    assert m["net_profit"] <= 0
    assert m.get("n_class_A", 0) == 0 or m["net_profit"] <= 0


def test_no_future_leak_in_signals(mk):
    # truncating the grid after t must not change episodes that completed before t
    cfg = engine.XConfig()
    cut = 20000
    a = engine.run(mk, cfg, 0, cut)["execs"]
    b = engine.run(mk, cfg, 0, len(mk.idx))["execs"]
    k = len(a) - 3                                   # ignore trailing trades near the cut
    if k > 0:
        pd.testing.assert_series_equal(a["net_pnl"].iloc[:k].reset_index(drop=True), b["net_pnl"].iloc[:k].reset_index(drop=True), check_names=False)


def test_min_delay_one_bar():
    assert engine.bars(0, 10) == 1


def test_test_lock(tmp_path, mk):
    lab = analysis.Lab(mk, log_path=str(tmp_path / "e.jsonl"))
    seg = analysis.segments(mk)["test"]
    lock = str(tmp_path / "l.json")
    lab.final_test(engine.XConfig(), seg, lock)
    with pytest.raises(RuntimeError):
        lab.final_test(engine.XConfig(), seg, lock)


def test_daily_trading_hour_mismatch():
    A, B = synthetic.instruments()
    idx = pd.bdate_range("2023-01-02", periods=10, tz="UTC")
    s = pd.Series(100.0, index=idx)
    out = analysis.daily_preliminary(A, B, s * 1.27 * 1.01, s, pd.Series(1.27, index=idx), 20)
    assert (out["class"] == "D").all() and (out["reason"] == "trading_hour_mismatch").all()
