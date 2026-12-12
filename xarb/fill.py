"""Order-book execution simulation (shared by xarb, the backtester's book broker and paper trading).
A buy consumes asks best-first, a sell consumes bids best-first. Nothing beyond the displayed depth is assumed to
exist: if the book runs out, the fill is partial. Resting (unmarketable) limit quantity is reported as unfilled:
queue position is unknown, so we never assume a passive fill."""
from __future__ import annotations

import dataclasses as dc
import math


@dc.dataclass
class Fill:
    side: str                 # buy | sell
    requested: float          # base quantity requested
    filled: float             # base quantity filled
    notional: float           # quote spent (buy) / received (sell), before fees
    best: float | None        # top-of-book price at execution
    levels: int               # levels touched
    worst: float | None       # last price touched
    requested_quote: float | None = None   # set when the order was sized in quote currency

    @property
    def avg(self):
        return self.notional / self.filled if self.filled > 0 else None

    @property
    def complete(self):
        if self.requested_quote is not None:
            return self.notional >= self.requested_quote * (1 - 1e-9)
        return self.filled >= self.requested * (1 - 1e-9)

    @property
    def unfilled(self):
        return max(self.requested - self.filled, 0.0)

    @property
    def slippage_bps(self):
        """Cost of walking the book vs the top price (always >= 0)."""
        if not self.filled or not self.best:
            return 0.0
        return (self.avg / self.best - 1) * 1e4 if self.side == "buy" else (1 - self.avg / self.best) * 1e4


def walk(levels, side: str, qty: float | None = None, quote: float | None = None, limit: float | None = None) -> Fill:
    """levels: [(price, size)] best-first for the side being consumed (asks for buy, bids for sell).
    Give qty (base) or quote (max quote to spend/receive). limit: stop at prices worse than this."""
    assert (qty is None) != (quote is None), "give exactly one of qty / quote"
    want_q = qty if qty is not None else math.inf
    want_n = quote if quote is not None else math.inf
    got_q = got_n = 0.0
    n = 0
    worst = None
    for p, s in levels:
        if limit is not None and ((side == "buy" and p > limit) or (side == "sell" and p < limit)):
            break
        take = min(s, want_q - got_q, (want_n - got_n) / p)
        if take <= 0:
            break
        got_q += take
        got_n += take * p
        n += 1
        worst = p
        if got_q >= want_q - 1e-15 or got_n >= want_n - 1e-12:
            break
    if qty is not None:
        return Fill(side, qty, got_q, got_n, levels[0][0] if levels else None, n, worst)
    ref = worst or (levels[0][0] if levels else None)
    req = got_q + ((want_n - got_n) / ref if ref and got_n < want_n else 0.0)
    return Fill(side, req, got_q, got_n, levels[0][0] if levels else None, n, worst, quote)


def round_down(qty: float, step: float | None, precision_mode: int | None = None) -> float:
    """Floor to the exchange's amount step. ccxt precision modes: 4 = TICK_SIZE (step), 2 = DECIMAL_PLACES."""
    if not step or qty <= 0:
        return max(qty, 0.0)
    if precision_mode == 2:
        step = 10 ** -int(step)
    return math.floor(qty / step + 1e-9) * step


def depth_quote(levels, within_bps: float, side: str) -> float:
    """Quote liquidity available within `within_bps` of the top of book."""
    if not levels:
        return 0.0
    top = levels[0][0]
    lim = top * (1 + within_bps / 1e4) if side == "buy" else top * (1 - within_bps / 1e4)
    return sum(p * s for p, s in levels if (p <= lim if side == "buy" else p >= lim))
