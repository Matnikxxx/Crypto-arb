"""Results layout (small JSON only; raw market data never goes here):
results/
  status.json                     latest job status per workflow
  connectivity/connectivity.json  exchange connectivity report
  history/coverage.json           stored candle coverage + quality
  capture/capture.json            last order-book capture run
  research/index.json, research/<id>.json
  backtests/index.json, backtests/<id>.json
  paper/<strategy>/state.json, paper/index.json
Every saved document carries `generated`, `kind`, `data_mode` and the config fingerprint."""
from __future__ import annotations

import os
import time

from core.util import iso, now_ms, read_json, write_json

ROOT = os.environ.get("RESULTS_DIR", "results")


def new_id(prefix: str) -> str:
    return f"{prefix}-{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}"


def save(kind: str, doc: dict, rid: str | None = None, summary_keys=(), root=None) -> str:
    """Write results/<kind>/<id>.json and add/replace its entry in results/<kind>/index.json."""
    root = root or ROOT
    rid = rid or doc.get("id") or new_id(kind)
    doc = {"id": rid, "kind": kind, "generated": iso(now_ms()), **doc}
    write_json(os.path.join(root, kind, f"{rid}.json"), doc)
    idx_path = os.path.join(root, kind, "index.json")
    idx = read_json(idx_path, {"items": []})
    idx["items"] = [i for i in idx["items"] if i.get("id") != rid]
    entry = {"id": rid, "generated": doc["generated"]}
    for k in summary_keys:
        cur = doc
        for part in k.split("."):
            cur = cur.get(part) if isinstance(cur, dict) else None
        entry[k.split(".")[-1]] = cur
    idx["items"].insert(0, entry)
    idx["items"] = idx["items"][:500]
    write_json(idx_path, idx)
    return rid


def set_status(job: str, state: str, detail: dict | None = None, root=None):
    root = root or ROOT
    p = os.path.join(root, "status.json")
    st = read_json(p, {"jobs": {}})
    st["jobs"][job] = {"state": state, "updated": iso(now_ms()), **(detail or {})}
    write_json(p, st)


if __name__ == "__main__":       # python -m reporting.results <job> <state> [key=value ...]
    import sys
    set_status(sys.argv[1], sys.argv[2], dict(a.split("=", 1) for a in sys.argv[3:]))
