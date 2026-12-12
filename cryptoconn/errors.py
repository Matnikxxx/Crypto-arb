"""API error classification. Categories drive retry policy and the availability report."""
from __future__ import annotations

import ccxt

STRONG_GEO = ("451", "restricted location", "unavailable for legal reasons", "block access from your country",
              "not available in your", "eligibility")           # unambiguous: win even when ccxt maps them to rate-limit
WEAK_GEO = ("geo", "country", "region", "forbidden", "access denied", "cloudfront", "vpn")


class ConnError(Exception):
    def __init__(self, category, message, cause=None):
        super().__init__(f"{category}: {message}")
        self.category, self.cause = category, cause


RETRYABLE = {"rate_limit", "network", "exchange_unavailable"}


def classify(ex: BaseException) -> str:
    """-> rate_limit | restricted | unsupported | bad_symbol | requires_auth | exchange_unavailable | network | exchange_error | unknown"""
    if isinstance(ex, ConnError):
        return ex.category
    msg = str(ex).lower()
    if any(h in msg for h in STRONG_GEO) or (any(h in msg for h in WEAK_GEO) and not isinstance(ex, ccxt.RateLimitExceeded)):
        return "restricted"
    if isinstance(ex, ccxt.NotSupported):
        return "unsupported"
    if isinstance(ex, ccxt.RateLimitExceeded) or isinstance(ex, ccxt.DDoSProtection) or "429" in msg:
        return "rate_limit"
    if isinstance(ex, ccxt.BadSymbol):
        return "bad_symbol"
    if isinstance(ex, (ccxt.AuthenticationError, ccxt.PermissionDenied)):
        return "requires_auth"
    if isinstance(ex, ccxt.ExchangeNotAvailable):
        return "exchange_unavailable"
    if isinstance(ex, ccxt.NetworkError):
        return "network"
    if isinstance(ex, ccxt.BaseError):
        return "exchange_error"
    if isinstance(ex, (TimeoutError, ConnectionError, OSError)):
        return "network"
    return "unknown"
