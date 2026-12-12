"""Record live order-book snapshots for equivalent spot instruments across exchanges (bounded run).
These recorded books are the only data that can support EXECUTABLE cross-exchange research; candles cannot.
  python -m marketdata.capture --minutes 20 [--exchanges okx,kraken,coinbase] [--assets BTC,ETH] [--every 15]"""
from __future__ import annotations

import argparse
import asyncio
import sys

from core import config as PC
from core.util import iso, now_ms, write_json
from cryptoconn import config as XC
from cryptoconn.rest import get_client

from .live import LiveMarketData
from .store import Store
from .universe import cross_exchange_groups


def plan(exchanges, assets, client_factory=None, max_groups=12) -> tuple[dict, dict, dict]:
    """Returns (symbols_by_exchange, groups, failures). Only instruments listed on >= 2 exchanges with the SAME
    base and quote are included."""
    cf = client_factory or (lambda ex: get_client(ex))
    mk, fails, clients = {}, {}, {}
    for ex in exchanges:
        try:
            clients[ex] = cf(ex)
            mk[ex] = clients[ex].markets()
        except Exception as e:
            fails[ex] = f"{type(e).__name__}: {str(e)[:160]}"
    groups = cross_exchange_groups(mk, assets)
    groups = dict(sorted(groups.items(), key=lambda kv: -len(kv[1]))[:max_groups])
    sym = {}
    for g in groups.values():
        for ex, m in g.items():
            sym.setdefault(ex, []).append(m.symbol)
    return sym, groups, fails


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=float, default=10); ap.add_argument("--every", type=float, default=15)
    ap.add_argument("--exchanges"); ap.add_argument("--assets"); ap.add_argument("--max-groups", type=int, default=12)
    ap.add_argument("--out", default="results/capture")
    a = ap.parse_args(argv)
    cfg = PC.load()
    split = lambda s: [x.strip() for x in s.split(",") if x.strip()] if s else None
    exchanges = split(a.exchanges) or cfg["universe"]["exchanges"]
    assets = split(a.assets) or cfg["universe"]["assets"][:6]
    sym, groups, fails = plan(exchanges, assets, max_groups=a.max_groups)
    store = Store(cfg["storage"]["db_path"])
    live = LiveMarketData(sym, xcfg=XC.load(only=list(sym)), poll_s=max(a.every, cfg["paper"]["poll_s"]), store=store,
                          record_every_s=a.every, max_age_ms=cfg["risk"]["max_data_age_ms"])
    t0 = now_ms()
    asyncio.run(live.run(a.minutes * 60))
    rep = {"generated": iso(now_ms()), "started": iso(t0), "minutes": a.minutes, "groups": {k: sorted(v) for k, v in groups.items()},
           "failed_exchanges": fails, "health": live.health(), "snapshots": store.snapshot_stats().to_dict("records")}
    write_json(f"{a.out}/capture.json", rep)
    print(f"recorded snapshots: {sum(r['n'] for r in rep['snapshots'])} across {len(rep['snapshots'])} exchange/symbol series")
    return 0 if rep["snapshots"] else 1


if __name__ == "__main__":
    sys.exit(main())
