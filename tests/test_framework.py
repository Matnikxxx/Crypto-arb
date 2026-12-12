import numpy as np
import pandas as pd
import pytest

from statarb import discovery, hedge, stats, synthetic
from statarb.config import Config
from statarb.walkforward import Runner, chrono_splits


def test_halflife_recovery():
    rng = np.random.default_rng(0)
    phi = 0.5 ** (1 / 10)
    s = np.zeros(20000)
    for t in range(1, len(s)):
        s[t] = phi * s[t - 1] + rng.normal()
    assert 8.5 < stats.half_life(s) < 11.5


def test_bh_monotone_and_bounded():
    q = stats.bh_qvalues(np.array([0.001, 0.04, 0.5, 0.9]))
    assert (q >= np.array([0.001, 0.04, 0.5, 0.9])).all() and q.max() <= 1


def test_eg_separates_coint_from_correlated_rw():
    rng = np.random.default_rng(1)
    x = np.cumsum(rng.normal(size=1000))
    y_c = x + rng.normal(size=1000)
    y_rw = x + np.cumsum(rng.normal(0.5, size=1000))
    assert stats.eg_test(y_c, x)[1] < 0.01
    assert stats.eg_test(y_rw, x)[1] > 0.05


@pytest.mark.parametrize("m", ["static", "rolling", "expanding", "kalman"])
def test_hedge_no_lookahead(m):
    p, *_ = synthetic.make_universe(n_days=400, per_sector=2, n_sectors=1, n_coint=1, n_break=0, seed=3)
    ly, lx = np.log(p.iloc[:, 1]), np.log(p.iloc[:, 0])
    full = hedge.compute(ly, lx, m, 60, 200)
    cut = hedge.compute(ly.iloc[:300], lx.iloc[:300], m, 60, 200)
    pd.testing.assert_frame_equal(full.iloc[:300], cut)
    z1, z2 = hedge.zscore(full["spread"], 30), hedge.zscore(cut["spread"], 30)
    np.testing.assert_allclose(z1.iloc[:300].values, z2.values, equal_nan=True)


@pytest.fixture(scope="module")
def uni():
    return synthetic.make_universe(n_days=1500, n_sectors=3, per_sector=8, n_coint=4, n_break=1, seed=7)


def cfg_fast(**kw):
    return Config(same_sector_only=True, **kw)


def test_discovery_recall_and_fdr(uni, tmp_path):
    p, v, sec, truth = uni
    cfg = cfg_fast()
    df = discovery.screen_pairs(np.log(p.iloc[200:704]), cfg, sec)  # 504d: EG has little power at 252d on noisy spreads
    found = {frozenset((r.y, r.x)) for r in df[df.status == "valid"].itertuples()}
    true = {frozenset(t) for t in truth["coint"]}
    assert len(found & true) >= 3
    assert len(found - true - {frozenset(t) for t in truth["broken"]}) <= 1


def test_null_universe_no_false_edge(tmp_path):
    p, v, sec, _ = synthetic.make_universe(n_days=1500, n_sectors=3, per_sector=8, null=True, seed=11)
    r = Runner(p, sec, v, log_path=str(tmp_path / "e.jsonl"))
    out = r.walk_forward(cfg_fast(), (0, 1500))
    assert out["metrics"].get("net_profit", 0) < 0.02 * 1e6      # no large spurious profit


def test_accounting_identity_and_costs(uni, tmp_path):
    p, v, sec, _ = uni
    r = Runner(p, sec, v, log_path=str(tmp_path / "e.jsonl"))
    cfg = cfg_fast()
    out = r.walk_forward(cfg, (0, 1500))
    assert len(out["trades"]) > 20
    assert out["daily"]["pnl"].sum() == pytest.approx(out["trades"]["pnl_net"].sum(), rel=1e-9, abs=1e-6)
    hi = r.walk_forward(cfg.replace(costs=cfg.costs.scaled(3.0)), (0, 1500))
    assert hi["metrics"]["net_profit"] < out["metrics"]["net_profit"]


def test_walkforward_no_future_leak(uni, tmp_path):
    p, v, sec, _ = uni
    a = Runner(p.iloc[:1200], sec, v.iloc[:1200], log_path=str(tmp_path / "a.jsonl")).walk_forward(cfg_fast(), (0, 1200))
    b = Runner(p, sec, v, log_path=str(tmp_path / "b.jsonl")).walk_forward(cfg_fast(), (0, 1500))
    common = a["daily"].index
    np.testing.assert_allclose(a["daily"]["pnl"].values, b["daily"].reindex(common)["pnl"].values, atol=1e-6)


def test_exec_delay_zero_rejected(uni):
    p, v, sec, _ = uni
    with pytest.raises(AssertionError):
        Runner(p, sec, v, log_path="/tmp/x.jsonl").walk_forward(cfg_fast(exec_delay=0), (0, 700))


def test_test_set_lock(uni, tmp_path):
    p, v, sec, _ = uni
    r = Runner(p, sec, v, log_path=str(tmp_path / "e.jsonl"))
    lock = str(tmp_path / "lock.json")
    r.final_test(cfg_fast(), chrono_splits(len(p))["test"], lock=lock)
    with pytest.raises(RuntimeError):
        r.final_test(cfg_fast(), chrono_splits(len(p))["test"], lock=lock)
