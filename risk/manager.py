"""Shared risk engine for backtests and paper trading. It can veto any OPENING order even when the strategy signal is
valid; every rejection is recorded with its reason. Orders that reduce/close risk are never blocked (blocking an exit
would increase risk). Breaching max drawdown or max daily loss halts new risk until reset (emergency stop);
`halt()` is the manual emergency stop."""
from __future__ import annotations

import dataclasses as dc

from backtest.portfolio import base_quote

QUOTE_BUFFER = 1.002       # available quote must exceed order notional by this factor (fees/price drift margin)


@dc.dataclass
class Limits:
    max_capital_allocation: float = 1.0
    max_position_pct: float = 0.5
    max_open_positions: int = 4
    max_daily_loss_pct: float = 0.05
    max_drawdown_pct: float = 0.2
    max_asset_exposure_pct: float = 0.6
    max_exchange_exposure_pct: float = 0.7
    min_net_profit_bps: float = 5.0
    max_slippage_bps: float = 30.0
    min_liquidity_quote: float = 500.0
    max_data_age_ms: int = 5000

    @classmethod
    def from_cfg(cls, d: dict):
        return cls(**{k: d[k] for k in cls.__dataclass_fields__ if k in d})


class RiskManager:
    def __init__(self, limits: Limits):
        self.lim = limits
        self.halted: str | None = None
        self.peak = None
        self.day, self.day_start = None, None
        self.rejections: dict[str, int] = {}
        self.events: list[dict] = []

    def halt(self, reason="manual_emergency_stop", ts=None):
        if not self.halted:
            self.halted = reason
            self.events.append({"ts": ts, "event": "halt", "reason": reason})

    def reset(self, ts=None):
        self.halted = None
        self.events.append({"ts": ts, "event": "reset"})

    def update(self, pf, now):
        eq = pf.equity()
        self.peak = eq if self.peak is None else max(self.peak, eq)
        day = now // 86_400_000
        if day != self.day:
            self.day, self.day_start = day, eq
        if self.peak > 0 and eq / self.peak - 1 <= -self.lim.max_drawdown_pct:
            self.halt(f"max_drawdown {eq / self.peak - 1:.2%}", now)
        if self.day_start and eq / self.day_start - 1 <= -self.lim.max_daily_loss_pct:
            self.halt(f"max_daily_loss {eq / self.day_start - 1:.2%}", now)

    def _no(self, reason):
        key = reason.split(" ")[0]
        self.rejections[key] = self.rejections.get(key, 0) + 1
        return False, reason

    def check(self, o, pf, now, open_trades=0):
        return self.check_group([o], pf, now, open_trades)

    def check_group(self, orders, pf, now, open_trades=0):
        """All legs of one decision (same trade_id) are approved or rejected together; exposure limits use the
        combined effect of the legs (a buy on A + sell on B of the same asset adds no net asset exposure)."""
        L = self.lim
        if self.halted:
            return self._no(f"halted ({self.halted})")
        eq = pf.equity()
        if eq <= 0:
            return self._no("non_positive_equity")
        o0 = orders[0]
        if o0.trade_id not in pf.trades and open_trades >= L.max_open_positions:
            return self._no(f"max_open_positions {open_trades}")
        d_asset, d_pos = {}, {}
        for o in orders:
            m = o.meta
            b, q = base_quote(o.symbol)
            px = o.ref_price or pf.price(o.exchange, b)
            if not px:
                return self._no("no_reference_price")
            notional = o.qty * px
            if notional > L.max_position_pct * eq:
                return self._no(f"max_position_size {notional:.2f} > {L.max_position_pct:.0%} of equity")
            if "data_age_ms" in m and m["data_age_ms"] > L.max_data_age_ms:
                return self._no(f"stale_data {m['data_age_ms']:.0f}ms")
            if m.get("net_bps") is not None and m["net_bps"] < L.min_net_profit_bps:
                return self._no(f"below_min_net_profit {m['net_bps']:.1f}bps")
            if m.get("slippage_bps") is not None and m["slippage_bps"] > L.max_slippage_bps:
                return self._no(f"max_slippage {m['slippage_bps']:.1f}bps")
            if m.get("liquidity_quote") is not None and m["liquidity_quote"] < L.min_liquidity_quote:
                return self._no(f"min_liquidity {m['liquidity_quote']:.0f}")
            if o.side == "buy" and pf.available(o.exchange, q) < notional * QUOTE_BUFFER:
                return self._no(f"insufficient_{q}_on_{o.exchange}")
            if o.side == "sell" and pf.available(o.exchange, b) < o.qty * (1 - 1e-9) and not pf.allow_short:
                return self._no(f"insufficient_{b}_on_{o.exchange}")
            delta = notional if o.side == "buy" else -notional
            d_asset[b] = d_asset.get(b, 0.0) + delta
            d_pos[(o.exchange, b)] = (d_pos.get((o.exchange, b), (px, 0.0))[0], d_pos.get((o.exchange, b), (px, 0.0))[1] + delta)
        ex = pf.exposure()
        for b, d in d_asset.items():
            old = ex["asset"].get(b, 0.0)
            new = old + d
            if abs(new) > abs(old) + 1e-12 and abs(new) > L.max_asset_exposure_pct * eq:
                return self._no(f"max_asset_exposure {b} {abs(new) / eq:.0%}")
        new_ex, new_g = dict(ex["exchange"]), ex["gross"]
        for (exn, b), (px, d) in d_pos.items():
            cur = pf.available(exn, b) * px
            chg = abs(cur + d) - abs(cur)
            new_ex[exn] = new_ex.get(exn, 0.0) + chg
            new_g += chg
            if chg > 1e-12 and new_ex[exn] > L.max_exchange_exposure_pct * eq:
                return self._no(f"max_exchange_exposure {exn} {new_ex[exn] / eq:.0%}")
        if new_g > ex["gross"] + 1e-12 and new_g > L.max_capital_allocation * eq:
            return self._no(f"max_capital_allocation {new_g / eq:.0%}")
        return True, ""

    def summary(self):
        return {"halted": self.halted, "rejections": dict(self.rejections), "events": self.events[-50:], "limits": dc.asdict(self.lim)}
