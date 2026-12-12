import json
import logging
import os

import pandas as pd
import pytest
import requests
import yaml

from marketdata import collect, errors as E, quality
from marketdata.quota import CreditLedger
from marketdata.store import DatasetStore
from marketdata.twelvedata import TwelveDataClient

KEY = "SECRET-KEY-123"


class Resp:
    def __init__(self, body, status=200, headers=None):
        self.body, self.status_code, self.headers = body, status, headers or {}

    def json(self):
        if self.body is None:
            raise ValueError("not json")
        return self.body


class FakeSession:
    def __init__(self, *responses):
        self.q, self.calls = list(responses), []

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append({"url": url, "params": dict(params or {}), "headers": dict(headers or {}), "timeout": timeout})
        r = self.q.pop(0) if len(self.q) > 1 else self.q[0]
        if isinstance(r, Exception):
            raise r
        return r


def daily_body(sym="KO", n=5, start="2024-01-02", mic="XNYS"):
    days = pd.bdate_range(start, periods=n)
    vals = [{"datetime": d.strftime("%Y-%m-%d"), "open": "10", "high": "11", "low": "9", "close": str(10 + i), "volume": "1000"} for i, d in enumerate(days[::-1])]
    return {"meta": {"symbol": sym, "interval": "1day", "currency": "USD", "exchange_timezone": "America/New_York", "exchange": "NYSE", "mic_code": mic},
            "values": vals, "status": "ok"}


def mk(*resp, budget=800, **kw):
    sl, t = [], [1_700_000_000.0]

    def sleep(s):                       # fake clock advances with every sleep: no real waiting, no infinite loop
        sl.append(s)
        t[0] += s
    led = CreditLedger(None, daily_budget=budget, clock=lambda: t[0], sleep=sleep)
    c = TwelveDataClient(KEY, session=FakeSession(*resp), ledger=led, sleep=sleep, **kw)
    c.sleeps = sl
    return c


# ---- auth / secrecy ----------------------------------------------------------------------
def test_auth_header_and_no_key_in_params():
    c = mk(Resp(daily_body()))
    c.candles("KO", "1day")
    call = c.s.calls[0]
    assert call["headers"]["Authorization"] == f"apikey {KEY}"
    assert "apikey" not in call["params"] and KEY not in json.dumps(call["params"]) and call["url"].endswith("/time_series")
    assert call["timeout"]


def test_missing_key_no_network(monkeypatch):
    monkeypatch.delenv("TWELVE_DATA_API_KEY", raising=False)
    s = FakeSession(Resp({}))
    with pytest.raises(E.MissingKeyError):
        TwelveDataClient(session=s)
    assert s.calls == []


def test_env_key_used_and_never_leaks(monkeypatch, caplog, capsys):
    monkeypatch.setenv("TWELVE_DATA_API_KEY", KEY)
    caplog.set_level(logging.DEBUG)
    c = TwelveDataClient(session=FakeSession(Resp({"code": 401, "message": f"bad key {KEY}", "status": "error"})), ledger=CreditLedger(None))
    with pytest.raises(E.AuthError) as ei:
        c.candles("KO")
    out = capsys.readouterr()
    for blob in (repr(c), str(c), str(ei.value), caplog.text, out.out, out.err):
        assert KEY not in blob


def test_no_hardcoded_key_in_repo_files():
    for root, _, fs in os.walk("."):
        if any(p in root for p in (".git", "__pycache__", ".pytest_cache", "results")):
            continue
        for f in fs:
            if f.endswith((".py", ".yml", ".json", ".md", ".example")):
                txt = open(os.path.join(root, f), errors="ignore").read()
                assert "TWELVE_DATA_API_KEY=" not in txt.replace("TWELVE_DATA_API_KEY=\n", "") or f.endswith(".md") or f == "test_marketdata.py"


# ---- retrieval ---------------------------------------------------------------------------
def test_daily_history_parsed_ascending():
    c = mk(Resp(daily_body(n=5)))
    k = c.candles("KO", "1day")
    assert k.df.index.is_monotonic_increasing and len(k.df) == 5 and k.mic_code == "XNYS" and k.df.index.tz is None
    assert k.df["close"].iloc[0] == 14.0 and k.df["close"].iloc[-1] == 10.0 and k.params.get("timezone") is None


def test_intraday_utc_aware_and_timezone_requested():
    body = {"meta": {"symbol": "KO", "currency": "USD", "exchange_timezone": "America/New_York"},
            "values": [{"datetime": "2024-01-02 14:35:00", "open": "1", "high": "2", "low": "1", "close": "1.5", "volume": "5"},
                       {"datetime": "2024-01-02 14:30:00", "open": "1", "high": "2", "low": "1", "close": "1.2", "volume": "5"}], "status": "ok"}
    c = mk(Resp(body))
    k = c.candles("KO", "5min")
    assert c.s.calls[0]["params"]["timezone"] == "UTC" and str(k.df.index.tz) == "UTC" and k.tz_stored == "UTC"
    assert k.df.index.is_monotonic_increasing


def test_batch_with_one_invalid_symbol():
    body = {"KO": daily_body("KO"), "ZZZZ": {"code": 400, "message": "**symbol** not found: ZZZZ", "status": "error"}}
    c = mk(Resp(body))
    r = c.candles_batch(["KO", "ZZZZ"])
    assert len(r["KO"].df) == 5 and isinstance(r["ZZZZ"], E.ProviderError)


def test_invalid_symbol_and_plan_restricted():
    with pytest.raises(E.SymbolNotFound):
        mk(Resp({"code": 400, "message": "**symbol** not found: ZZZZ", "status": "error"})).candles("ZZZZ")
    with pytest.raises(E.PlanRestricted):
        mk(Resp({"code": 403, "message": "available starting with Grow plan", "status": "error"})).candles("SHEL", mic_code="XLON")
    with pytest.raises(E.SymbolNotFound):
        mk(Resp({"code": 404, "message": "data not found", "status": "error"})).candles("KO")


def test_quote_has_no_invented_bid_ask():
    q = {"symbol": "KO", "close": "60.1", "datetime": "2024-01-02", "timestamp": 1704200000, "is_market_open": False}
    r = mk(Resp(q)).quote("KO")
    assert "bid" not in r and "ask" not in r


# ---- rate limits / network -----------------------------------------------------------------
def test_429_minute_limit_retries_with_backoff():
    c = mk(Resp({"code": 429, "message": "You have run out of API credits for the current minute", "status": "error"}, 429),
           Resp({"code": 429, "message": "run out of API credits for the current minute", "status": "error"}),
           Resp(daily_body()))
    assert len(c.candles("KO").df) == 5
    waits = [s for s in c.sleeps if s >= 1]
    assert len(c.s.calls) == 3 and waits[0] < waits[1]


def test_429_daily_limit_not_retried():
    c = mk(Resp({"code": 429, "message": "You have run out of API credits for the day", "status": "error"}, 429))
    with pytest.raises(E.DailyQuotaExceeded):
        c.candles("KO")
    assert len(c.s.calls) == 1 and c.ledger.remaining == 0
    with pytest.raises(E.DailyQuotaExceeded):
        c.candles("KO")                     # refuses locally: no further call
    assert len(c.s.calls) == 1


def test_persistent_429_raises_ratelimit():
    c = mk(Resp({"code": 429, "message": "per minute", "status": "error"}, 429), max_retries=2)
    with pytest.raises(E.RateLimitError):
        c.candles("KO")
    assert len(c.s.calls) == 3


def test_network_failure_retries_then_recovers_or_raises():
    c = mk(requests.ConnectionError(f"boom {KEY}"), requests.Timeout("t"), Resp(daily_body()))
    assert len(c.candles("KO").df) == 5 and len(c.s.calls) == 3
    c2 = mk(requests.ConnectionError("x"), max_retries=2)
    with pytest.raises(E.NetworkError) as ei:
        c2.candles("KO")
    assert KEY not in str(ei.value) and len(c2.s.calls) == 3
    c3 = mk(Resp({"message": "oops"}, 503), Resp(daily_body()))
    assert len(c3.candles("KO").df) == 5


def test_ledger_per_minute_window_and_daily_budget(tmp_path):
    t = [1000.0]
    sl = []

    def sleep(s):
        sl.append(s)
        t[0] += s
    led = CreditLedger(str(tmp_path / "u.json"), per_minute=8, daily_budget=10, clock=lambda: t[0], sleep=sleep)
    for _ in range(8):
        led.acquire(1)
        led.record(1)
    assert sl == []
    led.acquire(1)                                   # 9th credit within 60s must wait
    assert sl and sl[0] > 50
    led.record(1)
    with pytest.raises(E.DailyQuotaExceeded):
        led.acquire(5)                               # 9 used, budget 10
    led2 = CreditLedger(str(tmp_path / "u.json"), daily_budget=10, clock=lambda: t[0])
    assert led2.used == 9                            # persisted
    t[0] += 86400
    assert CreditLedger(str(tmp_path / "u.json"), daily_budget=10, clock=lambda: t[0]).used == 0


def test_ledger_budget_capped_at_plan_limit():
    assert CreditLedger(None, daily_budget=5000).budget == 800


# ---- quality -------------------------------------------------------------------------------
def _df(days, close=None):
    d = pd.DatetimeIndex(days, name="datetime")
    c = close if close is not None else [10.0] * len(d)
    return pd.DataFrame({"open": c, "high": [x + 1 for x in c], "low": [x - 1 for x in c], "close": c, "volume": 100.0}, index=d)


def test_quality_flags_but_never_fills():
    days = pd.bdate_range("2024-01-02", "2024-03-01").delete([10, 11])
    df = _df(days, [10 + 0.01 * i for i in range(len(days))])
    df.iloc[20, df.columns.get_loc("close")] = 30.0
    n = len(df)
    q = quality.check(df, "1day")
    assert q["stats"]["missing_candles"] == 2 and q["stats"]["return_outliers"] >= 1 and len(df) == n


def test_quality_hard_failures():
    d = pd.to_datetime(["2024-01-02", "2024-01-02", "2024-01-03"])
    df = _df(d)
    df.iloc[2, df.columns.get_loc("high")] = 1.0
    q = quality.check(df, "1day")
    assert not q["ok"] and any("duplicate" in h for h in q["hard"]) and any("high>=" in h for h in q["hard"])
    idx = pd.date_range("2024-01-02 14:30", periods=5, freq="5min")                 # naive intraday = invalid
    assert not quality.check(_df(idx), "5min")["ok"]


def test_intraday_gap_detection():
    idx = pd.date_range("2024-01-02 14:30", periods=20, freq="5min", tz="UTC").delete([5, 6, 7])
    q = quality.check(_df(idx), "5min")
    assert q["stats"]["intraday_gaps"] == 1 and q["stats"]["intraday_missing_bars"] == 3


def test_merge_incremental_detects_adjustment():
    old = _df(pd.bdate_range("2024-01-02", periods=10), [10.0] * 10)
    new_ok = _df(pd.bdate_range("2024-01-12", periods=4), [10.0] * 4)
    m, adj = quality.merge_incremental(old, new_ok)
    assert not adj and len(m) == 12
    _, adj2 = quality.merge_incremental(old, _df(pd.bdate_range("2024-01-12", periods=4), [5.0] * 4))      # split-adjusted history
    assert adj2


# ---- store / collect / caching / separation -------------------------------------------------
CFG = {"strategy": "statarb", "years": 1, "adjust": "all", "verify_first": True, "max_age_hours": 20, "daily": ["KO", "PEP"], "intraday": []}


def run_collect(tmp, cfg, client, **kw):
    return collect.run(cfg["strategy"], cfg, DatasetStore(cfg["strategy"], str(tmp)), client, **kw)


def test_collect_verify_then_download_then_cache(tmp_path):
    ok = daily_body("KO")
    c = mk(Resp({"KO": ok, "PEP": daily_body("PEP")}), Resp(daily_body("KO")), Resp(daily_body("PEP")))
    r1 = run_collect(tmp_path, CFG, c)
    assert [x["status"] for x in r1["jobs"]] == ["downloaded", "downloaded"]
    n = len(c.s.calls)
    r2 = run_collect(tmp_path, CFG, c)                       # fresh cache: ZERO new API calls
    assert [x["status"] for x in r2["jobs"]] == ["cached", "cached"] and len(c.s.calls) == n
    st = DatasetStore("statarb", str(tmp_path))
    df, meta = st.load("daily", "KO", None, None, "1day", "all")
    assert meta["provider"] == "twelvedata" and meta["interval"] == "1day" and meta["retrieved_at"] and meta["sha256"] and meta["adjust"] == "all"
    assert KEY not in json.dumps(meta) and len(df) == 5


def test_unavailable_symbol_recorded_and_not_reprobed(tmp_path):
    bad = {"KO": daily_body("KO"), "PEP": {"code": 400, "message": "**symbol** not found: PEP", "status": "error"}}
    c = mk(Resp(bad), Resp(daily_body("KO")))
    r = run_collect(tmp_path, CFG, c)
    assert {x["id"]: x["status"] for x in r["jobs"]} == {"KO@ANY": "downloaded", "PEP@ANY": "unavailable"}
    n = len(c.s.calls)
    run_collect(tmp_path, CFG, c, refresh=False)
    assert len(c.s.calls) == n                               # PEP not probed again


def test_incremental_update_and_corporate_action_refetch(tmp_path):
    base = daily_body("KO", n=10)
    c = mk(Resp({"KO": base}), Resp(base))
    cfg = dict(CFG, daily=["KO"])
    run_collect(tmp_path, cfg, c)
    tail = daily_body("KO", n=6, start="2024-01-09")          # overlaps last days, same closes? shift so overlap matches
    # make overlapping closes identical to stored history
    st = DatasetStore("statarb", str(tmp_path))
    df, _ = st.load("daily", "KO", None, None, "1day", "all")
    vals = [{"datetime": d.strftime("%Y-%m-%d"), "open": "1", "high": "99", "low": "1", "close": str(df["close"].get(d, 50.0)), "volume": "1"} for d in pd.bdate_range("2024-01-08", periods=8)[::-1]]
    c.s.q = [Resp({**base, "values": vals})]
    r = run_collect(tmp_path, cfg, c, refresh=True)
    assert r["jobs"][0]["status"] == "incremental"
    assert len(st.load("daily", "KO", None, None, "1day", "all")[0]) > len(df)
    split = [{**v, "close": "1.0"} for v in vals]             # overlap closes changed => adjusted
    c.s.q = [Resp({**base, "values": split}), Resp(base)]
    r = run_collect(tmp_path, cfg, c, refresh=True)
    assert r["jobs"][0]["status"] == "refetched_full"


def test_budget_exhaustion_defers_instead_of_exceeding(tmp_path):
    c = mk(Resp({"KO": daily_body("KO"), "PEP": daily_body("PEP")}), Resp(daily_body("KO")), budget=3)
    r = run_collect(tmp_path, CFG, c)                         # verify=2 credits, 1 left: one download, one deferred
    st = [x["status"] for x in r["jobs"]]
    assert st.count("deferred") == 1 and c.ledger.used <= 3


def test_failed_job_reported_not_swallowed(tmp_path):
    c = mk(requests.ConnectionError("down"), max_retries=1)
    r = run_collect(tmp_path, dict(CFG, verify_first=False, daily=["KO"]), c)
    assert r["jobs"][0]["status"] == "failed"


def test_strategy_separation(tmp_path):
    sa, xa = DatasetStore("statarb", str(tmp_path)), DatasetStore("xarb", str(tmp_path))
    assert sa.base != xa.base and not sa.base.startswith(xa.base) and not xa.base.startswith(sa.base)
    c = mk(Resp(daily_body("KO")))
    k = c.candles("KO")
    sa.save("daily", k, k.df, symbol="KO", mic=None, exchange=None)
    assert sa.exists("daily", "KO", None, None, "1day", "all") and not xa.exists("daily", "KO", None, None, "1day", "all")
    assert xa.load_panels()[0].empty and not sa.load_panels()[0].empty
    with pytest.raises(ValueError):
        DatasetStore("crypto", str(tmp_path))
    with pytest.raises(ValueError):
        collect.load_config("configs/xarb_collection.json", "statarb")
    s_cfg, x_cfg = collect.load_config("configs/statarb_collection.json", "statarb"), collect.load_config("configs/xarb_collection.json", "xarb")
    assert "instruments" not in s_cfg and "candidate_pairs" in x_cfg
    assert not {j.symbol for j in collect.build_jobs(s_cfg)} & {"SHEL"}


def test_path_traversal_blocked(tmp_path):
    with pytest.raises(AssertionError):
        DatasetStore("statarb", str(tmp_path)).path("../../x", "KO", None, None, "1day", "all")


def test_xarb_capabilities_records_missing_bid_ask(tmp_path):
    cfg = {"strategy": "xarb", "years": 1, "adjust": "all", "verify_first": False, "capabilities_probe": True, "daily": False, "intraday": [],
           "instruments": [{"id": "KO_NYSE", "symbol": "KO", "mic_code": "XNYS"}, {"id": "SHEL_LSE", "symbol": "SHEL", "mic_code": "XLON"}]}
    c = mk(Resp({"symbol": "KO", "close": "60", "timestamp": 1, "datetime": "2024-01-02", "exchange": "NYSE", "mic_code": "XNYS", "currency": "USD", "is_market_open": False}),
           Resp({"code": 403, "message": "plan", "status": "error"}))
    run_collect(tmp_path, cfg, c)
    caps = json.load(open(tmp_path / "xarb" / "capabilities.json"))["instruments"]
    assert caps["KO_NYSE"]["bid_ask"] is False and caps["KO_NYSE"]["order_book_depth"] is False
    assert caps["SHEL_LSE"]["status"] == "error"
    gaps = open(tmp_path / "xarb" / "reports" / "data_gaps.md").read()
    assert "UNVERIFIED" in gaps and "order-book depth" in gaps
    assert not (tmp_path / "statarb").exists()


def test_dry_run_needs_no_key_or_network(tmp_path, monkeypatch):
    monkeypatch.delenv("TWELVE_DATA_API_KEY", raising=False)
    assert collect.main(["--strategy", "statarb", "--dry-run", "--root", str(tmp_path)]) == 0
    assert collect.main(["--strategy", "statarb", "--root", str(tmp_path)]) == 2          # real run, no key


# ---- workflow hygiene ----------------------------------------------------------------------
def test_workflow_secret_scope():
    wf = yaml.safe_load(open(".github/workflows/collect-market-data.yml"))
    on = wf.get("on") or wf.get(True)
    assert set(on) == {"workflow_dispatch"}                       # manual only: no schedule / pull_request
    text = open(".github/workflows/collect-market-data.yml").read()
    assert text.count("secrets.TWELVE_DATA_API_KEY") == 1
    for jn, job in wf["jobs"].items():
        for step in job["steps"]:
            has = "secrets.TWELVE_DATA_API_KEY" in json.dumps(step)
            assert has == (step.get("name") == "Collect")
    assert "secrets." not in json.dumps(wf["jobs"]["persist"])
    for other in (".github/workflows/tests.yml", ".github/workflows/research.yml"):
        assert "secrets.TWELVE" not in open(other).read()
    assert "pull_request" in open(".github/workflows/tests.yml").read()


def test_env_example_and_gitignore():
    assert open(".env.example").read().strip().splitlines()[-1] == "TWELVE_DATA_API_KEY="
    assert ".env" in open(".gitignore").read().splitlines()
