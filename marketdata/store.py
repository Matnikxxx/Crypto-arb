"""Historical storage: one SQLite file (free, zero-infrastructure) with Parquet export.
Tables: candles (PK exchange,symbol,timeframe,ts => duplicates impossible), markets (metadata incl. fees/precision),
book_snapshots (top-N levels recorded from live runs, for executable cross-exchange research), collection_log.
Reads stream through cursors so research never has to load the whole database."""
from __future__ import annotations

import heapq
import json
import os
import sqlite3
from typing import Iterator

import pandas as pd

from core.util import now_ms

SCHEMA = """
CREATE TABLE IF NOT EXISTS candles(
  exchange TEXT, symbol TEXT, timeframe TEXT, ts INTEGER,
  open REAL, high REAL, low REAL, close REAL, volume REAL,
  PRIMARY KEY(exchange, symbol, timeframe, ts)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS markets(
  exchange TEXT, symbol TEXT, base TEXT, quote TEXT, type TEXT, active INTEGER,
  price_precision REAL, amount_precision REAL, precision_mode INTEGER, min_amount REAL, min_cost REAL,
  maker REAL, taker REAL, updated_ms INTEGER, PRIMARY KEY(exchange, symbol));
CREATE TABLE IF NOT EXISTS book_snapshots(
  exchange TEXT, symbol TEXT, ts_local INTEGER, ts_exchange INTEGER, source TEXT, bids TEXT, asks TEXT,
  PRIMARY KEY(exchange, symbol, ts_local)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS collection_log(
  run_ms INTEGER, exchange TEXT, symbol TEXT, timeframe TEXT, requests INTEGER, fetched INTEGER, inserted INTEGER,
  rejected INTEGER, first_ts INTEGER, last_ts INTEGER, status TEXT, detail TEXT);
CREATE INDEX IF NOT EXISTS snap_ts ON book_snapshots(ts_local);
"""

CANDLE_COLS = ["ts", "open", "high", "low", "close", "volume"]


class Store:
    def __init__(self, path="data/market.sqlite"):
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        self.path = path
        self.db = sqlite3.connect(path)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)

    def close(self):
        self.db.close()

    # ---- candles ---------------------------------------------------------------------------
    def insert_candles(self, exchange, symbol, timeframe, rows) -> int:
        """rows: iterable of (ts, o, h, l, c, v). Existing (exchange,symbol,tf,ts) rows are kept (INSERT OR IGNORE):
        history is append-only, nothing is silently overwritten. Returns number of NEW rows."""
        before = self.db.total_changes
        self.db.executemany("INSERT OR IGNORE INTO candles VALUES (?,?,?,?,?,?,?,?,?)",
                            [(exchange, symbol, timeframe, int(r[0]), *map(float, r[1:6])) for r in rows])
        self.db.commit()
        return self.db.total_changes - before

    def last_ts(self, exchange, symbol, timeframe):
        r = self.db.execute("SELECT MAX(ts) FROM candles WHERE exchange=? AND symbol=? AND timeframe=?", (exchange, symbol, timeframe)).fetchone()
        return r[0]

    def candles(self, exchange, symbol, timeframe, start=None, end=None) -> pd.DataFrame:
        q, a = "SELECT ts,open,high,low,close,volume FROM candles WHERE exchange=? AND symbol=? AND timeframe=?", [exchange, symbol, timeframe]
        if start is not None:
            q += " AND ts>=?"; a.append(int(start))
        if end is not None:
            q += " AND ts<?"; a.append(int(end))
        df = pd.read_sql_query(q + " ORDER BY ts", self.db, params=a)
        df.index = pd.to_datetime(df.pop("ts"), unit="ms", utc=True)
        return df

    def iter_candles(self, series: list[tuple], start=None, end=None, batch=5000) -> Iterator[tuple]:
        """Chronological merge of several (exchange, symbol, tf) series without loading them fully:
        yields (ts, exchange, symbol, tf, o, h, l, c, v) in ts order."""
        def gen(ex, sym, tf):
            last = (start - 1) if start is not None else -1
            while True:
                q = "SELECT ts,open,high,low,close,volume FROM candles WHERE exchange=? AND symbol=? AND timeframe=? AND ts>?"
                a = [ex, sym, tf, last]
                if end is not None:
                    q += " AND ts<?"; a.append(end)
                rows = self.db.execute(q + " ORDER BY ts LIMIT ?", a + [batch]).fetchall()
                if not rows:
                    return
                for r in rows:
                    yield (r[0], ex, sym, tf, *r[1:])
                last = rows[-1][0]
        return heapq.merge(*(gen(*s) for s in series), key=lambda r: r[0])

    def series(self) -> pd.DataFrame:
        return pd.read_sql_query("SELECT exchange,symbol,timeframe,COUNT(*) n,MIN(ts) first_ts,MAX(ts) last_ts FROM candles "
                                 "GROUP BY exchange,symbol,timeframe ORDER BY exchange,symbol,timeframe", self.db)

    def count_candles(self) -> int:
        return self.db.execute("SELECT COUNT(*) FROM candles").fetchone()[0]

    def panel(self, exchange, symbols, timeframe, field="close", start=None, end=None) -> pd.DataFrame:
        """Wide frame (ts x symbol). Missing bars stay NaN: never filled."""
        cols = {s: self.candles(exchange, s, timeframe, start, end)[field] for s in symbols}
        return pd.DataFrame(cols)

    # ---- markets ---------------------------------------------------------------------------
    def upsert_markets(self, markets) -> int:
        t = now_ms()
        self.db.executemany("INSERT OR REPLACE INTO markets VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                            [(m.exchange, m.symbol, m.base, m.quote, m.type, None if m.active is None else int(m.active),
                              m.price_precision, m.amount_precision, m.precision_mode, m.min_amount, m.min_cost, m.maker, m.taker, t)
                             for m in markets])
        self.db.commit()
        return len(markets)

    def market(self, exchange, symbol) -> dict | None:
        cur = self.db.execute("SELECT * FROM markets WHERE exchange=? AND symbol=?", (exchange, symbol))
        r = cur.fetchone()
        return dict(zip([d[0] for d in cur.description], r)) if r else None

    # ---- order-book snapshots --------------------------------------------------------------
    def insert_snapshot(self, ob, levels=20):
        self.db.execute("INSERT OR IGNORE INTO book_snapshots VALUES (?,?,?,?,?,?,?)",
                        (ob.exchange, ob.symbol, ob.local_ts_ms, ob.exchange_ts_ms, ob.source,
                         json.dumps(ob.bids[:levels]), json.dumps(ob.asks[:levels])))

    def commit(self):
        self.db.commit()

    def iter_snapshots(self, start=None, end=None, symbols=None) -> Iterator[tuple]:
        """Yields (ts_local, exchange, symbol, ts_exchange, source, bids, asks) chronologically (cursor-streamed)."""
        q, a = "SELECT ts_local,exchange,symbol,ts_exchange,source,bids,asks FROM book_snapshots WHERE 1=1", []
        if start is not None:
            q += " AND ts_local>=?"; a.append(start)
        if end is not None:
            q += " AND ts_local<?"; a.append(end)
        if symbols:
            q += f" AND symbol IN ({','.join('?' * len(symbols))})"; a.extend(symbols)
        for r in self.db.execute(q + " ORDER BY ts_local", a):
            yield (r[0], r[1], r[2], r[3], r[4], json.loads(r[5]), json.loads(r[6]))

    def snapshot_stats(self) -> pd.DataFrame:
        return pd.read_sql_query("SELECT exchange,symbol,COUNT(*) n,MIN(ts_local) first_ts,MAX(ts_local) last_ts FROM book_snapshots "
                                 "GROUP BY exchange,symbol", self.db)

    # ---- log / export ----------------------------------------------------------------------
    def log(self, **kw):
        cols = ["run_ms", "exchange", "symbol", "timeframe", "requests", "fetched", "inserted", "rejected", "first_ts", "last_ts", "status", "detail"]
        self.db.execute(f"INSERT INTO collection_log VALUES ({','.join('?' * len(cols))})", [kw.get(c) for c in cols])
        self.db.commit()

    def export_parquet(self, out_dir, timeframe=None) -> list[str]:
        """One Parquet file per (exchange, timeframe). Requires pyarrow."""
        os.makedirs(out_dir, exist_ok=True)
        paths = []
        q = "SELECT DISTINCT exchange, timeframe FROM candles" + (" WHERE timeframe=?" if timeframe else "")
        for ex, tf in self.db.execute(q, [timeframe] if timeframe else []).fetchall():
            df = pd.read_sql_query("SELECT symbol,ts,open,high,low,close,volume FROM candles WHERE exchange=? AND timeframe=? ORDER BY symbol,ts",
                                   self.db, params=[ex, tf])
            p = os.path.join(out_dir, f"{ex}_{tf}.parquet")
            df.to_parquet(p, index=False)
            paths.append(p)
        return paths
