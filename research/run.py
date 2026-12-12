"""Research entry point. Strategy families are researched separately and saved as separate reports.
  python -m research.run --family statarb [--exchange okx] [--timeframe 1h] [--assets BTC,ETH,...] [--search random --n-random 40]
  python -m research.run --family xarb [--assets BTC,ETH]
  python -m research.run --family both"""
from __future__ import annotations

import argparse
import sys
import time

from core import config as PC
from reporting import results

from . import statarb_research, xarb_research


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--family", choices=["statarb", "xarb", "both"], default="both")
    ap.add_argument("--exchange"); ap.add_argument("--timeframe"); ap.add_argument("--assets")
    ap.add_argument("--search", choices=["grid", "random"]); ap.add_argument("--n-random", type=int)
    ap.add_argument("--workers", type=int); ap.add_argument("--capital", type=float)
    ap.add_argument("--set", action="append", default=[])
    a = ap.parse_args(argv)
    cfg = PC.load(overrides=a.set)
    assets = [x.strip() for x in a.assets.split(",")] if a.assets else None
    fams = ["statarb", "xarb"] if a.family == "both" else [a.family]
    for fam in fams:
        t0 = time.time()
        if fam == "statarb":
            rep = statarb_research.run(cfg, a.exchange, a.timeframe, assets, a.search, a.n_random, a.workers, a.capital)
        else:
            rep = xarb_research.run(cfg, assets, a.capital, a.timeframe or "1h")
        rep["runtime_s"] = round(time.time() - t0, 1)
        rep["config_fingerprint"] = PC.fingerprint(cfg)
        rep["config_snapshot"] = {k: cfg[k] for k in ("statarb", "xarb", "research", "risk", "fees", "execution", "backtest")}
        rid = results.save("research", rep, rid=results.new_id(f"research-{fam}"),
                           summary_keys=("family", "status", "verdict", "exchange", "timeframe", "candles_available", "runtime_s"))
        print(f"{rid}: {rep.get('status')} | {rep.get('verdict', rep.get('detail', ''))}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
