"""Symbol normalisation and market equivalence. Only markets that agree on base, quote, market type and
(for derivatives) settle/linearity/contract size/expiry are equivalent. USD != USDT != USDC, ever.
Limitation: matching is by ticker; two different coins sharing a ticker cannot be detected here."""
from __future__ import annotations

from collections import defaultdict

ASSET_ALIASES = {"XBT": "BTC", "XXBT": "BTC", "XDG": "DOGE", "XXDG": "DOGE", "XETH": "ETH", "ZUSD": "USD", "ZEUR": "EUR"}


def canon_asset(code: str) -> str:
    c = (code or "").upper()
    return ASSET_ALIASES.get(c, c)


def market_key(m) -> tuple:
    """Hashable equivalence key. Spot: (base, quote, 'spot'). Derivatives include everything that changes economics."""
    base, quote = canon_asset(m.base), canon_asset(m.quote)
    if m.spot and not m.contract:
        return (base, quote, "spot")
    return (base, quote, m.type, canon_asset(m.settle or ""), m.linear, m.inverse, m.contract_size, m.expiry)


def key_str(k: tuple) -> str:
    return f"{k[0]}/{k[1]}:{k[2]}" + ("" if k[2] == "spot" else ":" + ":".join(str(x) for x in k[3:]))


def equivalence_groups(markets_by_exchange: dict, *, spot_only=True, require_active=True, min_exchanges=2) -> dict:
    """{key: {exchange: Market}} for keys present on >= min_exchanges. Markets with active=None are only
    accepted when require_active is False (an unknown status is not treated as tradable)."""
    g = defaultdict(dict)
    for ex, markets in markets_by_exchange.items():
        for m in markets:
            if spot_only and not (m.spot and not m.contract):
                continue
            if require_active and m.active is not True:
                continue
            g[market_key(m)].setdefault(ex, m)        # first listing wins; duplicates on one exchange are not merged
    return {k: v for k, v in g.items() if len(v) >= min_exchanges}
