"""Performance metrics from an engine run. Everything is NET of modelled fees, slippage and financing unless the key
says gross. Annualised figures are only reported when the tested period is long enough to mean something."""
from __future__ import annotations

import numpy as np
import pandas as pd

MIN_DAYS_FOR_ANNUAL = 30


def equity_frame(curve) -> pd.DataFrame:
    df = pd.DataFrame(curve, columns=["ts", "equity", "gross", "net"])
    df.index = pd.to_datetime(df.pop("ts"), unit="ms", utc=True)
    return df[~df.index.duplicated(keep="last")]


def summarize(curve, closed: list[dict], capital: float, *, fees=0.0, slippage=0.0, financing=0.0, rejected=None,
              partials=None, events=0) -> dict:
    m: dict = {"capital": capital, "events_processed": events}
    if not curve:
        return {**m, "note": "no equity points recorded"}
    eq = equity_frame(curve)
    final = float(eq["equity"].iloc[-1])
    span_days = (eq.index[-1] - eq.index[0]).total_seconds() / 86400
    dd = eq["equity"] / eq["equity"].cummax() - 1
    m.update(start=str(eq.index[0]), end=str(eq.index[-1]), days=round(span_days, 3), final_equity=final,
             net_pnl=final - capital, roi=final / capital - 1, max_drawdown=float(dd.min()), current_drawdown=float(dd.iloc[-1]),
             fees=fees, slippage=slippage, financing=financing)
    daily = eq["equity"].resample("1D").last().dropna()
    r = daily.pct_change().dropna()
    if span_days >= 2 and len(r) >= 2 and r.std() > 0:
        m["sharpe"] = float(r.mean() / r.std(ddof=1) * np.sqrt(365))
        dn = r[r < 0]
        m["sortino"] = float(r.mean() / dn.std(ddof=1) * np.sqrt(365)) if len(dn) > 1 and dn.std() > 0 else None
    else:
        m["sharpe"] = m["sortino"] = None
        m["sharpe_note"] = "period too short for a daily Sharpe/Sortino"
    m["annualized_return"] = float((final / capital) ** (365 / span_days) - 1) if span_days >= MIN_DAYS_FOR_ANNUAL and final > 0 else None
    m["avg_exposure"] = float((eq["gross"] / eq["equity"]).mean())
    m["time_in_market"] = float((eq["gross"] > 1e-9 * capital).mean())
    m["capital_utilization"] = m["avg_exposure"]
    m.update(trade_stats(closed, capital))
    m["gross_pnl"] = m["net_pnl"] + fees + slippage + financing
    m["rejected_orders"] = len(rejected or [])
    m["partial_or_failed_fills"] = len(partials or [])
    m["capital_examples"] = {str(c): {"final_equity": c * (1 + m["roi"]), "net_pnl": c * m["roi"]} for c in (100, 1000, 10000)}
    m["capital_examples_note"] = ("linear scaling of the simulated ROI; real results do not scale linearly once exchange "
                                  "minimum order sizes (small capital) or displayed liquidity (large capital) bind")
    return m


def trade_stats(closed: list[dict], capital: float) -> dict:
    n = len(closed)
    out = {"trades": n}
    if not n:
        return {**out, "wins": 0, "losses": 0, "win_rate": None, "profit_factor": None}
    p = np.array([t["net_pnl"] for t in closed])
    w, l = p[p > 0], p[p < 0]
    notional = np.array([max(t["notional"] / 2, 1e-12) for t in closed])
    out.update(wins=int((p > 0).sum()), losses=int((p < 0).sum()), win_rate=float((p > 0).mean()),
               avg_trade_pnl=float(p.mean()), avg_trade_return=float((p / notional).mean()),
               avg_win=float(w.mean()) if len(w) else 0.0, avg_loss=float(l.mean()) if len(l) else 0.0,
               reward_risk=float(w.mean() / abs(l.mean())) if len(w) and len(l) else None,
               profit_factor=float(w.sum() / abs(l.sum())) if len(l) else (None if not len(w) else float("inf")),
               best_trade=float(p.max()), worst_trade=float(p.min()),
               trade_gross_pnl=float(sum(t["gross_pnl"] for t in closed)), trade_net_pnl=float(p.sum()),
               avg_hold_hours=float(np.mean([(t["close_ts"] - t["open_ts"]) / 3.6e6 for t in closed])))
    return out


def monte_carlo(closed: list[dict], capital: float, runs=500, seed=0) -> dict | None:
    """Bootstrap the trade sequence (with replacement): how much of the result is ordering luck? Returns percentiles of
    final PnL and max drawdown. Assumes trades are independent: a simplification, stated in the report."""
    if len(closed) < 5 or runs <= 0:
        return None
    rng = np.random.default_rng(seed)
    p = np.array([t["net_pnl"] for t in closed])
    sims = rng.choice(p, size=(runs, len(p)), replace=True)
    eq = capital + np.cumsum(sims, axis=1)
    peak = np.maximum.accumulate(np.concatenate([np.full((runs, 1), capital), eq], axis=1), axis=1)[:, 1:]
    mdd = (eq / peak - 1).min(axis=1)
    fin = eq[:, -1] - capital
    q = lambda a: {f"p{k}": float(np.percentile(a, k)) for k in (5, 25, 50, 75, 95)}
    return {"runs": runs, "final_pnl": q(fin), "max_drawdown": q(mdd), "prob_loss": float((fin < 0).mean())}


def regimes(closes: pd.Series, window=30) -> pd.Series:
    """Market-condition label per bar from a reference close series, using ONLY past data:
    trend = sign of trailing `window` return (bull/bear/flat within +-2%), vol = trailing vol above/below its expanding median."""
    r = np.log(closes).diff()
    trend = closes / closes.shift(window) - 1
    vol = r.rolling(window).std()
    hi = vol > vol.expanding(window).median()
    t = np.where(trend > 0.02, "bull", np.where(trend < -0.02, "bear", "sideways"))
    lab = pd.Series([f"{a}_{'highvol' if b else 'lowvol'}" for a, b in zip(t, hi)], index=closes.index)
    lab[trend.isna() | vol.isna()] = "warmup"
    return lab


def by_regime(closed: list[dict], labels: pd.Series) -> dict:
    """Net PnL / trades / win rate grouped by the regime at trade OPEN time."""
    if not closed or labels is None or labels.empty:
        return {}
    idx = labels.index.as_unit("ms").asi8 if isinstance(labels.index, pd.DatetimeIndex) else np.asarray(labels.index)
    pos = np.searchsorted(idx, [t["open_ts"] for t in closed], side="right") - 1
    out = {}
    for t, i in zip(closed, pos):
        k = labels.iloc[i] if i >= 0 else "warmup"
        d = out.setdefault(k, {"trades": 0, "net_pnl": 0.0, "wins": 0})
        d["trades"] += 1
        d["net_pnl"] += t["net_pnl"]
        d["wins"] += t["net_pnl"] > 0
    for d in out.values():
        d["win_rate"] = d["wins"] / d["trades"]
    return out


def downsample(curve, n=1500) -> list:
    if len(curve) <= n:
        return [list(c) for c in curve]
    idx = np.linspace(0, len(curve) - 1, n).astype(int)
    return [list(curve[i]) for i in idx]
