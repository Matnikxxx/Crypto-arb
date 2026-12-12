"""Pre-funded cross-exchange arbitrage strategy for the event engine and paper trading.
Inventory: quote AND base are held on every exchange in advance; a buy on A and a sell on B happen without moving
anything between exchanges (no instant-transfer assumption). Inventory drifts as trades occur; when an exchange runs
out of quote or base, opportunities needing it are reported as inventory-limited instead of being taken.
Legs fill independently (separate latency per exchange, book may move or thin out): an unequal fill leaves a residual
position which is unwound on the next valid book (recorded as a leg mismatch)."""
from __future__ import annotations

from collections import Counter

from backtest.portfolio import Portfolio, base_quote

from .opportunity import Params, Venue, evaluate


def prefunded_portfolio(capital, quote, exchanges, start_prices: dict, inventory_split=0.5) -> Portfolio:
    """Split capital equally across exchanges; on each, hold `inventory_split` of it in base assets (equal per asset) at
    the first observed mid. Setup is treated as an existing deposit (no setup trades/fees are simulated)."""
    per_ex = capital / len(exchanges)
    pf = Portfolio(quote, {ex: per_ex for ex in exchanges})
    assets = sorted({a for (_, a) in start_prices})
    for ex in exchanges:
        for a in assets:
            px = start_prices.get((ex, a)) or next((v for (e, aa), v in start_prices.items() if aa == a), None)
            if not px:
                continue
            alloc = per_ex * inventory_split / len(assets)
            pf.bal[(ex, a)] += alloc / px
            pf.bal[(ex, quote)] -= alloc
            pf.marks[(ex, a)] = px
    return pf


class XArbStrategy:
    def __init__(self, groups: dict, params: Params, name="xarb", keep_opps=300):
        """groups: {'BTC/USDT:spot': {exchange: venue_meta_dict}} where venue_meta_dict holds Venue fields except book."""
        self.groups, self.p, self.name = groups, params, name
        self.n = 0
        self.active: dict[str, str] = {}             # group -> trade_id
        self.opps: list[dict] = []
        self.keep = keep_opps
        self.class_counts, self.reason_counts = Counter(), Counter()
        self.leg_mismatches = 0
        self.evaluations = 0

    def _inventory(self, pf, ctx, sym):
        b, q = base_quote(sym)
        reserved = {}
        for o in ctx.pending():
            k = (o.exchange, q if o.side == "buy" else b)
            reserved[k] = reserved.get(k, 0) + (o.qty * (o.ref_price or 0) if o.side == "buy" else o.qty)
        return lambda ex: (max(pf.available(ex, q) - reserved.get((ex, q), 0), 0.0), max(pf.available(ex, b) - reserved.get((ex, b), 0), 0.0))

    def on_step(self, ctx):
        out = []
        pf = ctx.portfolio
        for g, venues in self.groups.items():
            tid = self.active.get(g)
            if tid is not None:
                if ctx.pending(tid):
                    continue
                if tid in pf.trades:
                    out += self._unwind(ctx, g, tid)
                    continue
                del self.active[g]
            books = {ex: ctx.book(ex, v["symbol"]) for ex, v in venues.items()}
            books = {ex: ob for ex, ob in books.items() if ob is not None}
            if len(books) < 2:
                continue
            inv = self._inventory(pf, ctx, next(iter(venues.values()))["symbol"])
            best = None
            for b in books:
                for s in books:
                    if b == s:
                        continue
                    r = evaluate(Venue(book=books[b], **venues[b]), Venue(book=books[s], **venues[s]), self.p,
                                 inv(b)[0], inv(s)[1], now=ctx.now)
                    self.evaluations += 1
                    self.class_counts[r["class"]] += 1
                    if r["reason"]:
                        self.reason_counts[r["reason"]] += 1
                    if r["class"] in ("A", "B") or r.get("gross_spread_bps", -1) > 0:
                        self._log(ctx.now, g, r)
                    if r["class"] == "A" and (best is None or r["net_profit"] > best["net_profit"]):
                        best = r
            if best:
                out += self._enter(ctx, g, best, books)
        return out

    def _log(self, ts, g, r):
        self.opps.append({"ts": ts, "instrument": g, **{k: r.get(k) for k in (
            "buy_exchange", "sell_exchange", "buy_price", "sell_price", "gross_spread_bps", "qty", "fees", "slippage_cost",
            "latency_risk", "transfer_cost", "net_profit", "net_bps", "liquidity_quote", "required_capital", "class", "reason", "book_age_ms")}})
        if len(self.opps) > self.keep * 2:
            self.opps = self.opps[-self.keep:]

    def _enter(self, ctx, g, r, books):
        self.n += 1
        tid = f"{self.name}:{g}#{self.n}"
        self.active[g] = tid
        sym_b = self.groups[g][r["buy_exchange"]]["symbol"]
        sym_s = self.groups[g][r["sell_exchange"]]["symbol"]
        slip_bps = r["slippage_cost"] / max(r["buy_notional"], 1e-12) * 1e4
        meta = {"net_bps": r["net_bps"], "slippage_bps": slip_bps, "liquidity_quote": r["liquidity_quote"], "data_age_ms": r["book_age_ms"]}
        return [ctx.order(exchange=r["buy_exchange"], symbol=sym_b, side="buy", qty=r["qty"], trade_id=tid, ref_price=r["buy_price"], meta=meta),
                ctx.order(exchange=r["sell_exchange"], symbol=sym_s, side="sell", qty=r["qty"], trade_id=tid, ref_price=r["sell_price"], meta=meta)]

    def _unwind(self, ctx, g, tid):
        """Legs did not net out (partial/failed leg): flatten the residual on the best valid venue we hold inventory on."""
        legs = ctx.portfolio.open_legs(tid)
        out = []
        for asset, q in legs.items():
            if abs(q) < 1e-12:
                continue
            self.leg_mismatches += 1
            side = "sell" if q > 0 else "buy"
            best, best_px = None, None
            for ex, v in self.groups[g].items():
                ob = ctx.book(ex, v["symbol"])
                if ob is None or not ob.bids or not ob.asks or ob.is_stale(self.p.max_age_ms, ctx.now):
                    continue
                px = ob.bids[0][0] if side == "sell" else ob.asks[0][0]
                have = ctx.portfolio.available(ex, asset) if side == "sell" else ctx.portfolio.available(ex, ctx.portfolio.quote) / px
                if have < abs(q):
                    continue
                if best is None or (px > best_px if side == "sell" else px < best_px):
                    best, best_px = ex, px
            if best:
                out.append(ctx.order(exchange=best, symbol=self.groups[g][best]["symbol"], side=side, qty=abs(q), trade_id=tid,
                                     opening=False, ref_price=best_px, reason="unwind_residual_leg"))
        return out

    def stats(self) -> dict:
        return {"evaluations": self.evaluations, "classes": dict(self.class_counts), "reasons": dict(self.reason_counts.most_common(15)),
                "trades_started": self.n, "leg_mismatches": self.leg_mismatches}


def venue_meta(exchange, symbol, market: dict | None, fee_bps, fee_source, latency_ms) -> dict:
    m = market or {}
    return {"exchange": exchange, "symbol": symbol, "taker_bps": fee_bps, "fee_source": fee_source,
            "amount_step": m.get("amount_precision"), "precision_mode": m.get("precision_mode"),
            "min_amount": m.get("min_amount"), "min_cost": m.get("min_cost"), "latency_ms": latency_ms}
