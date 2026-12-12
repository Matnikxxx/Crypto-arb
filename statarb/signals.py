"""Incremental spread / z-score model. `update()` receives one bar at a time and only ever uses data up to that bar,
so it cannot look ahead by construction (tests also verify prefix invariance).
Spread types:
  ratio : s = Py / Px                       (price ratio, equal-notional legs)
  log   : s = ln Py - ln Px                 (log spread, equal-notional legs)
  hedge : s = ln Py - alpha - beta ln Px    (hedge-ratio spread; beta from static/rolling/expanding/kalman fit)"""
from __future__ import annotations

import math
from collections import deque

import numpy as np


class SpreadModel:
    def __init__(self, spread_type="hedge", hedge_method="rolling", lookback=120, static_fit=None, delta=1e-5):
        if spread_type == "hedge" and hedge_method == "static" and static_fit is None:
            raise ValueError("static hedge needs (alpha, beta) fitted on a training window")
        self.type, self.method, self.n = spread_type, hedge_method, int(lookback)
        self.static, self.delta = static_fit, delta
        self.ly, self.lx = deque(maxlen=self.n), deque(maxlen=self.n)
        self.sx = self.sxx = self.sy = self.sxy = 0.0; self.count = 0       # expanding sums
        self.spreads = deque(maxlen=self.n)
        self.kf = None
        self.alpha = self.beta = None

    def _hedge(self, ly, lx):
        if self.method == "static":
            return self.static
        if self.method == "expanding":
            self.count += 1; self.sx += lx; self.sy += ly; self.sxx += lx * lx; self.sxy += lx * ly
            n = self.count
            var = self.sxx / n - (self.sx / n) ** 2
            if n < self.n or var <= 0:
                return None
            b = (self.sxy / n - self.sx / n * self.sy / n) / var
            return self.sy / n - b * self.sx / n, b
        if self.method == "rolling":
            if len(self.lx) < self.n:
                return None
            x, y = np.asarray(self.lx), np.asarray(self.ly)
            vx = x.var()
            if vx <= 0:
                return None
            b = ((x - x.mean()) * (y - y.mean())).mean() / vx
            return y.mean() - b * x.mean(), b
        if self.method == "kalman":
            if self.kf is None:
                if len(self.lx) < self.n:
                    return None
                X = np.column_stack([np.asarray(self.lx), np.ones(len(self.lx))])
                th = np.linalg.lstsq(X, np.asarray(self.ly), rcond=None)[0]
                ve = max(float(np.var(np.asarray(self.ly) - X @ th)), 1e-10)
                self.kf = [th, ve * np.linalg.pinv(X.T @ X), ve]
                return th[1], th[0]
            th, P, ve = self.kf
            xt = np.array([lx, 1.0])
            Pp = P + np.eye(2) * self.delta
            prior = (th[1], th[0])                      # state BEFORE seeing this bar's y: no look-ahead in the spread
            e = ly - xt @ th
            S = xt @ Pp @ xt + ve
            K = Pp @ xt / S
            self.kf = [th + K * e, Pp - np.outer(K, xt) @ Pp, ve]
            return prior
        raise ValueError(f"unknown hedge method {self.method}")

    def update(self, py: float, px: float) -> dict | None:
        if not (py > 0 and px > 0):
            return None
        ly, lx = math.log(py), math.log(px)
        self.ly.append(ly); self.lx.append(lx)
        if self.type == "ratio":
            s, a, b = py / px, 0.0, 1.0
        elif self.type == "log":
            s, a, b = ly - lx, 0.0, 1.0
        else:
            h = self._hedge(ly, lx)
            if h is None:
                return None
            a, b = h
            s = ly - a - b * lx
        self.alpha, self.beta = a, b
        self.spreads.append(s)
        if len(self.spreads) < max(10, self.n // 2):
            return {"spread": s, "z": None, "alpha": a, "beta": b}
        arr = np.asarray(self.spreads)
        sd = arr.std(ddof=1)
        return {"spread": s, "z": (s - arr.mean()) / sd if sd > 0 else None, "alpha": a, "beta": b,
                "mean": float(arr.mean()), "sd": float(sd)}
