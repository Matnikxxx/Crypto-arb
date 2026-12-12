"""Platform configuration: load configs/platform.json, apply overrides, validate against configs/schema.json.
The same schema drives the dashboard's Configuration page, so both sides reject the same mistakes.
  python -m core.config validate [--config path] [--set risk.max_drawdown_pct=0.1 ...]"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import sys

DEFAULT_PATH = "configs/platform.json"
SCHEMA_PATH = "configs/schema.json"


class ConfigError(ValueError):
    pass


def flatten(d: dict, prefix="") -> dict:
    out = {}
    for k, v in d.items():
        if k.startswith("_"):
            continue
        key = f"{prefix}{k}"
        if isinstance(v, dict) and not _is_leaf_dict(key):
            out.update(flatten(v, key + "."))
        else:
            out[key] = v
    return out


_LEAF_DICTS: set[str] = set()


def _is_leaf_dict(key):
    return key in _LEAF_DICTS


def _schema(path=SCHEMA_PATH):
    s = json.load(open(path))
    _LEAF_DICTS.clear()
    _LEAF_DICTS.update(k for k, r in s["rules"].items() if r["type"] == "dict")
    return s


def _type_ok(t, v):
    num = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool)
    if t == "number":
        return num(v)
    if t == "int":
        return isinstance(v, int) and not isinstance(v, bool)
    if t == "bool":
        return isinstance(v, bool)
    if t == "str":
        return isinstance(v, str)
    if t == "dict":
        return isinstance(v, dict)
    if t == "list[str]":
        return isinstance(v, list) and all(isinstance(x, str) for x in v)
    if t == "list[number]":
        return isinstance(v, list) and all(num(x) for x in v)
    return False


def validate(cfg: dict, schema_path=SCHEMA_PATH) -> list[str]:
    """Returns a list of human-readable errors (empty = valid)."""
    s = _schema(schema_path)
    rules, flat, errs = s["rules"], flatten(cfg), []
    for k in flat:
        if k not in rules:
            errs.append(f"{k}: unknown key")
    for k, r in rules.items():
        if k not in flat:
            errs.append(f"{k}: missing")
            continue
        v = flat[k]
        if not _type_ok(r["type"], v):
            errs.append(f"{k}: expected {r['type']}, got {type(v).__name__}")
            continue
        vals = v if isinstance(v, list) else [v]
        if "enum" in r:
            bad = [x for x in vals if x not in r["enum"]]
            if bad:
                errs.append(f"{k}: {bad} not in {r['enum']}")
        if "min" in r and any(x < r["min"] for x in vals if not isinstance(x, str)):
            errs.append(f"{k}: below minimum {r['min']}")
        if "max" in r and any(x > r["max"] for x in vals if not isinstance(x, str)):
            errs.append(f"{k}: above maximum {r['max']}")
        if "min_items" in r and len(v) < r["min_items"]:
            errs.append(f"{k}: needs at least {r['min_items']} item(s)")
    if not errs:
        for expr, msg in s.get("cross", []):
            if not _eval_cross(expr, flat):
                errs.append(f"{msg} ({expr})")
    return errs


def _eval_cross(expr, flat):
    """Tiny safe evaluator: 'a.b [+ c.d] OP e.f' with OP in < > <= >=."""
    import operator
    ops = {"<=": operator.le, ">=": operator.ge, "<": operator.lt, ">": operator.gt}
    for sym in ("<=", ">=", "<", ">"):
        if f" {sym} " in expr:
            lhs, rhs = expr.split(f" {sym} ")
            val = lambda side: sum(float(flat[t.strip()]) if t.strip() in flat else float(t) for t in side.split("+"))
            return ops[sym](val(lhs), val(rhs))
    raise ConfigError(f"bad cross rule {expr}")


def set_path(cfg: dict, dotted: str, value):
    cur = cfg
    parts = dotted.split(".")
    for p in parts[:-1]:
        cur = cur.setdefault(p, {})
    cur[parts[-1]] = value


def parse_override(s: str):
    """'risk.max_drawdown_pct=0.1' -> ('risk.max_drawdown_pct', 0.1). Values parsed as JSON when possible."""
    k, _, v = s.partition("=")
    try:
        return k.strip(), json.loads(v)
    except json.JSONDecodeError:
        return k.strip(), v


def load(path=DEFAULT_PATH, overrides=None, check=True) -> dict:
    cfg = json.load(open(path))
    cfg = copy.deepcopy(cfg)
    for o in overrides or []:
        k, v = parse_override(o) if isinstance(o, str) else o
        set_path(cfg, k, v)
    if check:
        errs = validate(cfg)
        if errs:
            raise ConfigError("invalid configuration:\n  " + "\n  ".join(errs))
    return cfg


def fingerprint(cfg: dict) -> str:
    """Stable hash of a config, recorded in every report for reproducibility."""
    return hashlib.sha256(json.dumps(cfg, sort_keys=True, default=str).encode()).hexdigest()[:16]


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["validate", "show"])
    ap.add_argument("--config", default=DEFAULT_PATH)
    ap.add_argument("--set", action="append", default=[])
    a = ap.parse_args(argv)
    try:
        cfg = load(a.config, a.set)
    except ConfigError as e:
        print(e)
        return 1
    print(json.dumps(cfg, indent=1) if a.cmd == "show" else f"OK {a.config} fingerprint={fingerprint(cfg)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
