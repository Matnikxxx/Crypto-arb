"""Performance metrics. All inputs are NET of modelled costs."""
from __future__ import annotations

import numpy as np
import pandas as pd

ANN = 252


def _streak(neg: np.ndarray) -> int:
    best = cur = 0
    for v in neg:
        cur = cur + 1 if v else 0
        best = max(best, cur)
    return best


def compute(daily: pd.DataFrame, trades: pd.DataFrame, capital: float, mkt_ret: pd.Series | None = None) -> dict:
    r = daily["pnl"] / capital
    n = len(r)
    years = max(n / ANN, 1e-9)
    eq = (1 + r).cumprod() * capital
    dd = eq / eq.cummax() - 1
    sd = r.std(ddof=1) if n > 1 else np.nan
    dn = r[r < 0].std(ddof=1) if (r < 0).sum() > 1 else np.nan
    tot = float(daily["pnl"].sum())
    m = {
        "n_days": n, "net_profit": tot, "net_roi": tot / capital,
        "ann_return": float(r.mean() * ANN), "cagr": float((eq.iloc[-1] / capital) ** (1 / years) - 1) if n else np.nan,
        "ann_vol": float(sd * np.sqrt(ANN)) if n > 1 else np.nan,
        "sharpe": float(r.mean() / sd * np.sqrt(ANN)) if sd and sd > 0 else 0.0,
        "sortino": float(r.mean() / dn * np.sqrt(ANN)) if dn and dn > 0 else 0.0,
        "t_stat": float(r.mean() / sd * np.sqrt(n)) if sd and sd > 0 else 0.0,
        "max_drawdown": float(dd.min()) if n else np.nan,
        "cvar5_daily": float(r[r <= r.quantile(0.05)].mean()) if n > 20 else np.nan,
        "exposure": float((daily["gross"] > 0).mean()),
        "capital_utilisation": float(daily["gross"].mean() / capital),
        "avg_net_dollar_exposure": float(daily["net_dollar"].mean() / capital),
        "total_cost": float(daily["cost"].sum()),
        "profit_per_100_deployed": float(tot / (daily["gross"].mean() * years) * 100) if daily["gross"].mean() > 0 else 0.0,
    }
    nt = len(trades)
    m["n_trades"] = nt
    if nt:
        p = trades["pnl_net"]
        w, l = p[p > 0], p[p < 0]
        m.update({
            "win_rate": float((p > 0).mean()), "avg_trade_return": float((p / trades["gross"]).mean()),
            "avg_win": float(w.mean()) if len(w) else 0.0, "avg_loss": float(l.mean()) if len(l) else 0.0,
            "reward_risk": float(w.mean() / abs(l.mean())) if len(w) and len(l) else np.nan,
            "profit_factor": float(w.sum() / abs(l.sum())) if len(l) else np.inf,
            "worst_trade": float(p.min()), "losing_streak": _streak((p.values < 0)),
            "avg_hold": float(trades["hold_days"].mean()), "median_hold": float(trades["hold_days"].median()),
            "max_adverse_z": float(trades["max_abs_z"].max()),
            "turnover_per_year": float(2 * trades["gross"].sum() / capital / years),
            "stop_rate": float((trades["exit_reason"] == "stop").mean()),
        })
    if mkt_ret is not None and n > 30:
        mr = mkt_ret.reindex(r.index).fillna(0)
        v = mr.var()
        m["market_beta"] = float(np.cov(r, mr)[0, 1] / v) if v > 0 else np.nan
        m["market_corr"] = float(np.corrcoef(r, mr)[0, 1]) if r.std() > 0 and mr.std() > 0 else np.nan
    return m


def equity(daily, capital):
    return (1 + daily["pnl"] / capital).cumprod() * capital


def by_regime(daily: pd.DataFrame, capital: float, mkt_ret: pd.Series) -> pd.DataFrame:
    """Net Sharpe/profit by calendar year and by market-vol regime (labels use full-period median: reporting only)."""
    r = daily["pnl"] / capital
    vol = mkt_ret.rolling(60).std().reindex(r.index)
    hi = vol > vol.median()
    out = {}
    for k, g in r.groupby(r.index.year):
        out[f"year_{k}"] = g
    out["vol_high"], out["vol_low"] = r[hi.fillna(False)], r[~hi.fillna(False)]
    rows = {k: {"net_profit": g.sum() * capital, "sharpe": g.mean() / g.std() * np.sqrt(ANN) if g.std() > 0 else 0.0, "n": len(g)}
            for k, g in out.items() if len(g) > 20}
    return pd.DataFrame(rows).T
