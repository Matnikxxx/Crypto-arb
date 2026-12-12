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


MANIFEST = ".pulled"


def _digests(root) -> dict:
    import hashlib
    out = {}
    for d, _, files in os.walk(root):
        for f in files:
            p = os.path.join(d, f)
            rel = os.path.relpath(p, root)
            if rel != MANIFEST:
                out[rel] = hashlib.sha1(open(p, "rb").read()).hexdigest()
    return out


def mark_pulled(root=None):
    """Record what was pulled, so `sync` can tell which files this job changed."""
    root = root or ROOT
    write_json(os.path.join(root, MANIFEST), _digests(root))


def sync(local, branch) -> list[str]:
    """Copy into `branch` only the files this job changed since `mark_pulled`, merging the shared files
    (status.json, */index.json) with the branch copy, so concurrent jobs never drop or revert each other's results."""
    import shutil
    pulled = read_json(os.path.join(local, MANIFEST), {})
    changed = [r for r, h in _digests(local).items() if pulled.get(r) != h and not r.endswith(".tmp")]
    for rel in changed:
        src, dst = os.path.join(local, rel), os.path.join(branch, rel)
        name = os.path.basename(rel)
        if os.path.exists(dst) and name == "status.json":
            a, b = read_json(dst, {"jobs": {}}), read_json(src, {"jobs": {}})
            for job, v in b["jobs"].items():
                if v.get("updated", "") >= a["jobs"].get(job, {}).get("updated", ""):
                    a["jobs"][job] = v
            write_json(dst, a)
        elif os.path.exists(dst) and name == "index.json" and "items" in read_json(src, {}):
            mine = read_json(src, {})
            ids = {i.get("id") for i in mine["items"]}
            items = mine["items"] + [i for i in read_json(dst, {"items": []}).get("items", []) if i.get("id") not in ids]
            mine["items"] = sorted(items, key=lambda i: i.get("generated", ""), reverse=True)[:500]
            write_json(dst, mine)
        else:
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(src, dst)
    return changed


if __name__ == "__main__":
    # python -m reporting.results <job> <state> [key=value ...] | mark-pulled | sync <branch_results_dir>
    import sys
    if sys.argv[1] == "mark-pulled":
        mark_pulled()
    elif sys.argv[1] == "sync":
        print(f"{len(sync(ROOT, sys.argv[2]))} changed result files")
    else:
        set_status(sys.argv[1], sys.argv[2], dict(a.split("=", 1) for a in sys.argv[3:]))
