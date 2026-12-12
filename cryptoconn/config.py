import json
import os

DEFAULT_PATH = "configs/crypto_exchanges.json"


def load(path=DEFAULT_PATH, only=None, exclude=None) -> dict:
    """Returns {"defaults": {...}, "exchanges": {id: merged settings}} restricted to enabled exchanges.
    Overrides: only/exclude args, or env CRYPTO_EXCHANGES_ENABLED / CRYPTO_EXCHANGES_DISABLED (comma lists)."""
    cfg = json.load(open(path))
    d = cfg.get("defaults", {})
    only = only if only is not None else _env("CRYPTO_EXCHANGES_ENABLED")
    exclude = set(exclude if exclude is not None else _env("CRYPTO_EXCHANGES_DISABLED") or [])
    out = {}
    for ex, s in cfg["exchanges"].items():
        merged = {**d, **s}
        on = merged.get("enabled", True) if not only else ex in only
        if on and ex not in exclude:
            out[ex] = merged
    return {"defaults": d, "exchanges": out, "all": list(cfg["exchanges"])}


def _env(name):
    v = os.environ.get(name, "").strip()
    return [x.strip() for x in v.split(",") if x.strip()] or None
