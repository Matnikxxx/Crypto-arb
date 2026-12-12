"""Pairs-trading strategy (one pair, one exchange, one quote currency) for the event engine and paper trading.
Long spread = buy Y / sell X; short spread = sell Y / buy X. Legs are sized by notional with the hedge ratio.
The legs are separate orders: they can fill at different times or partially; any imbalance (residual exposure) is
re-targeted on later bars and recorded. Exits: mean reversion, stop-loss z, maximum holding period."""
from __future__ import annotations

import dataclasses as dc

from backtest.portfolio import base_quote

from .signals import SpreadModel


@dc.dataclass
class PairParams:
    spread_type: str = "hedge"
    hedge_method: str = "rolling"
    lookback: int = 120
    z_entry: float = 2.0
    z_exit: float = 0.5
    z_stop: float = 3.5
    max_hold_bars: int = 240
    pair_notional_pct: float = 0.4
    allow_short: bool = True
    max_repair_attempts: int = 3

    @classmethod
    def from_dict(cls, d):
        return cls(**{k: d[k] for k in cls.__dataclass_fields__ if k in d})


class PairsStrategy:
    def __init__(self, exchange, sym_y, sym_x, params: PairParams, static_fit=None, name=None, record_signals=True, trade_from=None):
        self.ex, self.y, self.x, self.p = exchange, sym_y, sym_x, params
        self.name = name or f"statarb:{exchange}:{sym_y}~{sym_x}"
        self.model = SpreadModel(params.spread_type, params.hedge_method, params.lookback, static_fit)
        self.by, self.bx = base_quote(sym_y)[0], base_quote(sym_x)[0]
        self.last_ts = None
        self.pos, self.trade_id, self.target, self.bars_held, self.repairs = 0, None, {}, 0, 0
        self.n = 0
        self.exit_reason: dict[str, str] = {}
        self.entry_info: dict[str, dict] = {}
        self.skipped: dict[str, int] = {}
        self.signals: list[tuple] = []
        self.record = record_signals
        self.last = None
        self.closing = False
        self.trade_from = trade_from        # model warms up on earlier bars; no NEW entries before this time (ms)
        self.warming = False                # paper warm-up on historical bars: update the model only, never act

    def _skip(self, why):
        self.skipped[why] = self.skipped.get(why, 0) + 1

    def on_step(self, ctx):
        by, bx = ctx.bar(self.ex, self.y), ctx.bar(self.ex, self.x)
        if by is None or bx is None or by[0] != bx[0] or by[0] == self.last_ts:
            return []                                     # need both legs' bar for the same, new timestamp
        self.last_ts = by[0]
        sig = self.model.update(by[4], bx[4])
        self.last = sig
        z = sig["z"] if sig else None
        if self.warming:
            return []
        if self.record and sig:
            self.signals.append((ctx.now, sig["spread"], z))
        pf = ctx.portfolio
        orders = []
        if self.trade_id and self.trade_id not in pf.trades and not ctx.pending(self.trade_id):
            self.pos, self.trade_id, self.closing = 0, None, False      # trade fully closed
        if self.pos == 0 or self.trade_id is None:
            if z is None:
                return []
            if self.trade_from is not None and ctx.now < self.trade_from:
                return []
            if abs(z) >= self.p.z_entry and abs(z) < self.p.z_stop:
                orders = self._enter(ctx, -1 if z > 0 else 1, by[4], bx[4], sig["beta"], z)
            return orders
        self.bars_held += 1
        reason = None
        if z is None:
            reason = "model_invalid"
        elif (self.pos == 1 and z >= -self.p.z_exit) or (self.pos == -1 and z <= self.p.z_exit):
            reason = "mean_revert"
        elif abs(z) >= self.p.z_stop:
            reason = "stop_loss"
        elif self.bars_held >= self.p.max_hold_bars:
            reason = "max_hold"
        if reason and not self.closing:
            self.closing = True
            self.exit_reason[self.trade_id] = reason
        if ctx.pending(self.trade_id):
            return []
        if self.closing:
            return self._flatten(ctx, by[4], bx[4])
        return self._repair(ctx, by[4], bx[4])

    def _enter(self, ctx, side, py, px, beta, z):
        if beta is None or beta <= 0:
            self._skip("nonpositive_hedge_ratio")
            return []
        if not self.p.allow_short:
            self._skip("short_leg_not_allowed")       # every pair trade needs one short leg
            return []
        eq = ctx.portfolio.equity()
        N = self.p.pair_notional_pct * eq
        wy, wx = 1 / (1 + beta), beta / (1 + beta)
        qy, qx = N * wy / py, N * wx / px
        self.n += 1
        self.trade_id = f"{self.name}#{self.n}"
        self.pos, self.bars_held, self.repairs, self.closing = side, 0, 0, False
        self.target = {self.by: side * qy, self.bx: -side * qx}
        self.entry_info[self.trade_id] = {"side": "long_spread" if side == 1 else "short_spread", "z": z, "beta": beta}
        return [ctx.order(exchange=self.ex, symbol=self.y, side="buy" if side == 1 else "sell", qty=qy, trade_id=self.trade_id, ref_price=py),
                ctx.order(exchange=self.ex, symbol=self.x, side="sell" if side == 1 else "buy", qty=qx, trade_id=self.trade_id, ref_price=px)]

    def _flatten(self, ctx, py, px):
        legs = ctx.portfolio.open_legs(self.trade_id)
        out = []
        for asset, q in legs.items():
            if abs(q) < 1e-12:
                continue
            sym, ref = (self.y, py) if asset == self.by else (self.x, px)
            out.append(ctx.order(exchange=self.ex, symbol=sym, side="sell" if q > 0 else "buy", qty=abs(q), trade_id=self.trade_id,
                                 opening=False, ref_price=ref, reason=self.exit_reason.get(self.trade_id, "")))
        return out

    def _repair(self, ctx, py, px):
        """Re-target legs that filled partially / failed (residual exposure). Gives up after max_repair_attempts
        and flattens instead of carrying an unhedged position."""
        legs = ctx.portfolio.open_legs(self.trade_id)
        out = []
        for asset, tgt in self.target.items():
            have = legs.get(asset, 0.0)
            diff = tgt - have
            if abs(diff) <= abs(tgt) * 0.02:
                continue
            if self.repairs >= self.p.max_repair_attempts:
                self.closing = True
                self.exit_reason[self.trade_id] = "unhedged_leg_unwound"
                return self._flatten(ctx, py, px)
            sym, ref = (self.y, py) if asset == self.by else (self.x, px)
            out.append(ctx.order(exchange=self.ex, symbol=sym, side="buy" if diff > 0 else "sell", qty=abs(diff), trade_id=self.trade_id,
                                 ref_price=ref, reason="residual_repair", meta={"same_trade": True}))
        if out:
            self.repairs += 1
        return out

    def residual(self, ctx_portfolio, py, px) -> float:
        """Current residual (unhedged) exposure in quote vs target, for reporting."""
        if not self.trade_id:
            return 0.0
        legs = ctx_portfolio.open_legs(self.trade_id)
        return abs((legs.get(self.by, 0) - self.target.get(self.by, 0)) * py) + abs((legs.get(self.bx, 0) - self.target.get(self.bx, 0)) * px)

    def state(self) -> dict:
        return {"name": self.name, "pos": self.pos, "trade_id": self.trade_id, "bars_held": self.bars_held, "target": self.target,
                "last_signal": self.last, "skipped": self.skipped}
