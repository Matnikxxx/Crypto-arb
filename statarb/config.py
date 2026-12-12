"""Experiment configuration. Every experiment is fully described (and hashed) by a Config."""
from __future__ import annotations

import dataclasses as dc
import hashlib
import json


@dc.dataclass(frozen=True)
class Costs:
    """Per-leg, per-side costs in bps of traded notional. Daily-candle approximation."""
    half_spread_bps: float = 2.0
    commission_bps: float = 0.5
    slippage_bps: float = 2.0
    impact_bps: float = 1.0          # flat impact when no ADV data
    impact_coeff: float = 0.1        # sqrt-impact coefficient when ADV data exists
    borrow_bps_annual: float = 50.0  # on short notional (general collateral; HTB higher)
    short_div_yield_annual: float = 0.0  # only if prices are NOT total-return adjusted

    def one_way_bps(self) -> float:
        return self.half_spread_bps + self.commission_bps + self.slippage_bps

    def scaled(self, k: float) -> "Costs":
        return dc.replace(
            self, half_spread_bps=self.half_spread_bps * k, commission_bps=self.commission_bps * k,
            slippage_bps=self.slippage_bps * k, impact_bps=self.impact_bps * k,
            borrow_bps_annual=self.borrow_bps_annual * k)


@dc.dataclass(frozen=True)
class Config:
    # --- discovery (formation window) ---
    formation_days: int = 252
    test_days: int = 63
    corr_min: float = 0.5            # prefilter on log-return correlation; NEVER sufficient alone
    fdr_alpha: float = 0.05          # Benjamini-Hochberg level over all pairs tested
    adf_alpha: float = 0.05
    require_kpss: bool = True        # KPSS must NOT reject stationarity at 5%
    halflife_min: float = 2.0
    halflife_max: float = 30.0
    beta_drift_max: float = 0.5      # |beta_h2/beta_h1 - 1| across formation halves
    max_pairs_per_fold: int = 10
    max_pairs_per_stock: int = 2
    same_sector_only: bool = False
    min_adv_usd: float = 0.0         # liquidity requirement (needs ADV data)
    # --- spread / signals ---
    hedge: str = "static"            # static | rolling | expanding | kalman
    hedge_window: int = 120
    kalman_delta: float = 1e-5
    z_window: int = 60
    entry_z: float = 2.0
    exit_z: float = 0.5
    stop_z: float = 4.0
    max_hold: int = 40
    breakdown_check: bool = False    # exit/avoid when rolling ADF on spread fails
    breakdown_p: float = 0.20
    vol_exit_mult: float = 0.0       # >0: exit/avoid when 20d spread-change vol > mult * 120d
    # --- portfolio / execution ---
    max_positions: int = 10
    sizing: str = "equal"            # equal | invvol
    capital: float = 1_000_000.0
    leverage: float = 1.0            # gross exposure target as multiple of capital when full
    exec_delay: int = 1              # signal at close t, fill at close t+delay (>=1)
    fill_ratio: float = 1.0          # partial fills (applied to both legs)
    max_participation: float = 0.05  # of lagged ADV$, if ADV data present
    hard_to_borrow: tuple = ()       # symbols never shorted
    costs: Costs = dc.field(default_factory=Costs)

    def replace(self, **kw) -> "Config":
        return dc.replace(self, **kw)

    def to_dict(self) -> dict:
        return dc.asdict(self)

    def hash(self) -> str:
        return hashlib.sha1(json.dumps(self.to_dict(), sort_keys=True, default=str).encode()).hexdigest()[:10]

    def discovery_key(self) -> tuple:
        keys = ("formation_days", "test_days", "corr_min", "fdr_alpha", "adf_alpha", "require_kpss",
                "halflife_min", "halflife_max", "beta_drift_max", "max_pairs_per_fold",
                "max_pairs_per_stock", "same_sector_only", "min_adv_usd")
        d = self.to_dict()
        return tuple(d[k] for k in keys)
