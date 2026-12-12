"""Small shared helpers: timeframes, UTC time, NaN-safe JSON output."""
from __future__ import annotations

import json
import math
import os
import time

TF_MS = {"1m": 60_000, "3m": 180_000, "5m": 300_000, "15m": 900_000, "30m": 1_800_000, "1h": 3_600_000,
         "2h": 7_200_000, "4h": 14_400_000, "6h": 21_600_000, "12h": 43_200_000, "1d": 86_400_000, "1w": 604_800_000}


def tf_ms(tf: str) -> int:
    if tf not in TF_MS:
        raise ValueError(f"unknown timeframe {tf}")
    return TF_MS[tf]


def bars_per_year(tf: str) -> float:
    return 365 * 86_400_000 / tf_ms(tf)          # crypto trades 24/7/365


def now_ms() -> int:
    return int(time.time() * 1000)


def iso(ms) -> str | None:
    return None if ms is None else time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ms / 1000))


def clean(o):
    """Make an object JSON-safe: NaN/inf -> None, numpy scalars -> python, tuples -> lists."""
    if isinstance(o, dict):
        return {str(k): clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [clean(v) for v in o]
    if hasattr(o, "item") and not isinstance(o, (str, bytes)):
        try:
            o = o.item()
        except (ValueError, AttributeError):
            pass
    if isinstance(o, float) and (math.isnan(o) or math.isinf(o)):
        return None
    return o


def write_json(path: str, obj, indent=1):
    """Atomic write (tmp + rename) so a cancelled workflow never leaves half a file."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(clean(obj), f, indent=indent, default=str)
    os.replace(tmp, path)


def read_json(path, default=None):
    try:
        return json.load(open(path))
    except (FileNotFoundError, json.JSONDecodeError):
        return default
