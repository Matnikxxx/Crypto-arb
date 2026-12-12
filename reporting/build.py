"""Build the static dashboard site from saved results (no server, no live connection).
  python -m reporting.build [--results results] [--out site]
Copies dashboard/ (HTML/JS/CSS) and every results JSON into <out>/data/, writes data/manifest.json describing what
exists and when it was generated, and writes results/REPORT.md (plain-text summary for the workflow log)."""
from __future__ import annotations

import argparse
import glob
import os
import shutil
import sys

from core.util import iso, now_ms, read_json, write_json


def manifest(results_dir: str) -> dict:
    files = sorted(os.path.relpath(p, results_dir) for p in glob.glob(os.path.join(results_dir, "**", "*.json"), recursive=True))
    files = [f for f in files if not f.endswith(".tmp")]
    paper = read_json(os.path.join(results_dir, "paper", "index.json"))
    return {"built": iso(now_ms()), "repository": os.environ.get("GITHUB_REPOSITORY", ""), "ref": os.environ.get("GITHUB_REF_NAME", ""),
            "files": files, "has": {k: any(f.startswith(k + "/") or f == k + ".json" for f in files)
                                    for k in ("connectivity", "history", "capture", "research", "backtests", "paper", "status")},
            "paper_slots": sorted(f for f in files if f.startswith("paper/") and f.endswith("state.json")),
            "paper_running": bool(paper and not paper.get("final")),
            "notice": "Static snapshot of saved results. Nothing on this page is streamed live from exchanges."}


def report_md(results_dir: str) -> str:
    L = ["# Crypto arbitrage platform: latest saved results", "", f"Built {iso(now_ms())}. Simulation and research only; no real orders.", ""]
    con = read_json(os.path.join(results_dir, "connectivity", "connectivity.json"))
    if con:
        L += ["## Exchange connectivity", f"Generated {con.get('generated')}", "", "| exchange | status | spot pairs | WS |", "|---|---|---|---|"]
        for ex, r in con.get("exchanges", {}).items():
            L.append(f"| {ex} | {r.get('status')} | {r.get('spot_pairs')} | {(r.get('ws') or {}).get('status')} |")
        L.append("")
    cov = read_json(os.path.join(results_dir, "history", "coverage.json"))
    if cov:
        L += ["## Historical data", f"Total stored candles: {cov.get('total_candles')} across {len(cov.get('coverage', []))} series", ""]
    for kind, title in (("research", "Research runs"), ("backtests", "Backtests")):
        idx = read_json(os.path.join(results_dir, kind, "index.json"))
        if idx and idx.get("items"):
            L += [f"## {title}", ""]
            for it in idx["items"][:10]:
                L.append("- " + ", ".join(f"{k}={v}" for k, v in it.items() if v is not None))
            L.append("")
    p = read_json(os.path.join(results_dir, "paper", "index.json"))
    if p:
        L += ["## Paper trading", f"Updated {p.get('updated')}; stop reason: {p.get('stop_reason')}", ""]
        for k, v in (p.get("slots") or {}).items():
            L.append(f"- {k}: equity {v.get('equity'):.4f}, realized {v.get('realized_pnl'):.4f}")
        L += [f"- note: {n}" for n in p.get("notes", [])[-10:]]
    return "\n".join(L) + "\n"


def build(results_dir="results", out="site", dashboard_dir="dashboard", config_dir="configs") -> dict:
    if os.path.isdir(out):
        shutil.rmtree(out)
    shutil.copytree(dashboard_dir, out)
    data = os.path.join(out, "data")
    if os.path.isdir(results_dir):
        shutil.copytree(results_dir, data, dirs_exist_ok=True, ignore=shutil.ignore_patterns("*.tmp", "*.md", "STOP", ".pulled"))
    os.makedirs(os.path.join(data, "config"), exist_ok=True)
    for f in ("platform.json", "schema.json", "crypto_exchanges.json"):
        shutil.copy(os.path.join(config_dir, f), os.path.join(data, "config", f))
    m = manifest(results_dir if os.path.isdir(results_dir) else data)
    write_json(os.path.join(data, "manifest.json"), m)
    if os.path.isdir(results_dir):
        open(os.path.join(results_dir, "REPORT.md"), "w").write(report_md(results_dir))
    return m


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", default="results"); ap.add_argument("--out", default="site")
    a = ap.parse_args(argv)
    m = build(a.results, a.out)
    print(f"site built in {a.out}/ with {len(m['files'])} data files")
    if os.path.exists(os.path.join(a.results, "REPORT.md")):
        print(open(os.path.join(a.results, "REPORT.md")).read())
    return 0


if __name__ == "__main__":
    sys.exit(main())
