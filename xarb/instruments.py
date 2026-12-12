"""Instrument-equivalence registry. Relationships are derived from identifiers (ISIN / issuer / ADR
ratio metadata) and NEVER from company-name similarity (§5)."""
from __future__ import annotations

import dataclasses as dc
from enum import IntEnum

import pandas as pd


class Rel(IntEnum):
    IDENTICAL = 1      # same fungible security, different venues
    DUAL_LISTED = 2
    ADR = 3
    RELATED = 4        # relative-value only
    UNVERIFIED = 5


@dc.dataclass(frozen=True)
class Instrument:
    id: str
    company: str
    name: str
    ticker: str
    exchange: str
    mic: str
    currency: str
    isin: str
    itype: str = "common"            # common | ordinary | adr | gdr | preferred
    share_class: str = "ordinary"
    ratio: float = 1.0               # underlying shares per ONE unit of this instrument
    underlying_isin: str = ""        # ADRs: ISIN of underlying share
    issuer_id: str = ""              # LEI
    tz: str = "America/New_York"
    open: str = "09:30"
    close: str = "16:00"
    settlement_days: int = 1
    restrictions: str = ""           # e.g. "no_transfer", "conversion_suspended"
    source: str = ""                 # authority for ISIN/ratio (prospectus, depositary, exchange)
    verified: bool = False           # ISIN + ratio confirmed against `source`


def relationship(a: Instrument, b: Instrument) -> Rel:
    if not (a.verified and b.verified and a.source and b.source):
        return Rel.UNVERIFIED if not (a.issuer_id and a.issuer_id == b.issuer_id) else Rel.RELATED
    if a.isin and a.isin == b.isin and a.share_class == b.share_class:
        return Rel.IDENTICAL if a.currency == b.currency else Rel.DUAL_LISTED
    for adr, und in ((a, b), (b, a)):
        if adr.itype in ("adr", "gdr") and adr.underlying_isin and adr.underlying_isin == und.isin and adr.ratio > 0:
            return Rel.ADR
    if a.issuer_id and a.issuer_id == b.issuer_id:
        return Rel.RELATED
    return Rel.UNVERIFIED


def strict_eligible(a: Instrument, b: Instrument) -> bool:
    return relationship(a, b) in (Rel.IDENTICAL, Rel.DUAL_LISTED, Rel.ADR)


def transferable(a: Instrument, b: Instrument) -> bool:
    """False => only pre-funded (separate inventory pools) execution is admissible (§4.2)."""
    return "no_transfer" not in (a.restrictions + b.restrictions) and "suspended" not in (a.restrictions + b.restrictions)


def registry_frame(pairs: list[tuple[Instrument, Instrument]]) -> pd.DataFrame:
    rows = []
    for a, b in pairs:
        r = relationship(a, b)
        rows.append({"a": a.id, "b": b.id, "relationship": r.name, "class": int(r), "strict_eligible": strict_eligible(a, b),
                     "transferable": transferable(a, b), "ccy_a": a.currency, "ccy_b": b.currency,
                     "ratio_a": a.ratio, "ratio_b": b.ratio, "isin_a": a.isin, "isin_b": b.isin, "source_a": a.source, "source_b": b.source})
    return pd.DataFrame(rows)
