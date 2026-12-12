"""Which concrete market represents an asset on an exchange, and what it costs to trade.
Resolution is by canonical base AND an explicit quote: BTC/USDT and BTC/USD are different instruments and are never
substituted for each other. Spot only, active only (status unknown is not treated as tradable)."""
from __future__ import annotations

from cryptoconn.symbols import canon_asset, equivalence_groups, key_str, market_key


def spot_index(markets) -> dict:
    """{(BASE, QUOTE): Market} for active spot markets (canonical asset codes)."""
    out = {}
    for m in markets:
        if m.spot and not m.contract and m.active is True:
            out.setdefault((canon_asset(m.base), canon_asset(m.quote)), m)
    return out


def quote_for(exchange: str, universe_cfg: dict) -> list[str]:
    q = universe_cfg.get("quote_by_exchange", {}).get(exchange)
    return [q] if q else list(universe_cfg["quote_preference"])


def resolve(markets, assets, quotes) -> dict:
    """{asset: Market}. For each asset take the first quote in `quotes` that this exchange lists actively.
    Assets without a matching market are simply absent (reported by the caller, never guessed)."""
    idx = spot_index(markets)
    out = {}
    for a in assets:
        for q in quotes:
            m = idx.get((canon_asset(a), canon_asset(q)))
            if m:
                out[a] = m
                break
    return out


def resolve_single_quote(markets, assets, quotes) -> tuple[str | None, dict]:
    """Pairs trading needs ONE quote currency for every leg (no USD/USDT mixing). Pick the quote covering most assets."""
    idx = spot_index(markets)
    best = (None, {})
    for q in quotes:
        got = {a: idx[(canon_asset(a), canon_asset(q))] for a in assets if (canon_asset(a), canon_asset(q)) in idx}
        if len(got) > len(best[1]):
            best = (q, got)
    return best


def taker_fee_bps(exchange: str, market: dict | object | None, fees_cfg: dict) -> tuple[float, str]:
    """(fee in bps, source). Order of preference from config: explicit override, the exchange's public fee published
    through ccxt market metadata, then the configured conservative default. Source is always reported."""
    for src in fees_cfg["source_order"]:
        if src == "override" and exchange in fees_cfg.get("overrides_taker_bps", {}):
            return float(fees_cfg["overrides_taker_bps"][exchange]), "override"
        if src == "ccxt_market" and market is not None:
            t = market.get("taker") if isinstance(market, dict) else getattr(market, "taker", None)
            if t is not None and t >= 0:
                return float(t) * 1e4, "ccxt_market"
        if src == "default":
            return float(fees_cfg["default_taker_bps"]), "default"
    return float(fees_cfg["default_taker_bps"]), "default"


def cross_exchange_groups(markets_by_exchange: dict, assets=None) -> dict:
    """{'BTC/USDT:spot': {exchange: Market}} for spot instruments listed actively on >= 2 exchanges."""
    g = equivalence_groups(markets_by_exchange, spot_only=True, require_active=True, min_exchanges=2)
    if assets:
        keep = {canon_asset(a) for a in assets}
        g = {k: v for k, v in g.items() if k[0] in keep}
    return {key_str(k): v for k, v in g.items()}


__all__ = ["spot_index", "resolve", "resolve_single_quote", "taker_fee_bps", "cross_exchange_groups", "market_key", "quote_for"]
