"""
whatif.py — simple, transparent scenario maths for "what happens if we change X?".

Model (per period, all inputs explicit so the result can be checked by hand):
  volume_mult   = (1 + volume_change) * (1 + elasticity * price_change)
  revenue       = base_revenue * (1 + price_change) * volume_mult
  variable cost = base_variable_cost * volume_mult * (1 + unit_cost_change)
  profit        = revenue - variable cost - fixed_cost
Both baseline and scenario grow by `monthly_growth` each month over the horizon.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List


@dataclass
class Scenario:
    base_revenue: float                 # revenue per month today
    base_variable_cost: float = 0.0     # costs that scale with volume, per month
    fixed_cost: float = 0.0             # costs that do not, per month
    price_change: float = 0.0           # +0.05 = raise prices 5%
    volume_change: float = 0.0          # +0.02 = 2% more units, independent of price
    elasticity: float = 0.0             # -1.5: a 1% price rise loses 1.5% of volume
    unit_cost_change: float = 0.0       # +0.03 = unit costs up 3%
    monthly_growth: float = 0.0         # underlying trend applied to both lines
    months: int = 12


def _month(s: Scenario, price: float, vol: float, ucost: float, growth_factor: float) -> Dict[str, float]:
    volume_mult = (1 + vol) * (1 + s.elasticity * price)
    volume_mult = max(volume_mult, 0.0)
    revenue = s.base_revenue * (1 + price) * volume_mult * growth_factor
    var_cost = s.base_variable_cost * volume_mult * (1 + ucost) * growth_factor
    profit = revenue - var_cost - s.fixed_cost
    return {"revenue": revenue, "variable_cost": var_cost, "profit": profit}


def run(s: Scenario) -> Dict[str, Any]:
    if s.months < 1 or s.months > 60:
        raise ValueError("months must be between 1 and 60.")
    if s.base_revenue < 0 or s.base_variable_cost < 0 or s.fixed_cost < 0:
        raise ValueError("Base revenue and costs cannot be negative.")
    if s.price_change <= -1 or s.volume_change <= -1 or s.unit_cost_change <= -1:
        raise ValueError("A change of -100% or lower is not allowed.")
    base_series: List[Dict[str, float]] = []
    scen_series: List[Dict[str, float]] = []
    for m in range(1, s.months + 1):
        g = (1 + s.monthly_growth) ** (m - 1)
        b = _month(s, 0.0, 0.0, 0.0, g)
        c = _month(s, s.price_change, s.volume_change, s.unit_cost_change, g)
        base_series.append({"month": m, **{k: round(v, 2) for k, v in b.items()}})
        scen_series.append({"month": m, **{k: round(v, 2) for k, v in c.items()}})

    def total(series, key):
        return round(sum(x[key] for x in series), 2)

    def summary(series):
        rev, prof = total(series, "revenue"), total(series, "profit")
        return {"revenue": rev, "variable_cost": total(series, "variable_cost"), "profit": prof,
                "margin_pct": round(100.0 * prof / rev, 1) if rev else None}

    b, c = summary(base_series), summary(scen_series)
    delta = {k: round(c[k] - b[k], 2) for k in ("revenue", "variable_cost", "profit")}
    delta["profit_pct"] = round(100.0 * delta["profit"] / abs(b["profit"]), 1) if b["profit"] else None

    # how profit reacts to the price lever alone (same other assumptions)
    sensitivity = []
    for p in (-0.10, -0.05, 0.0, 0.05, 0.10):
        t = sum(_month(s, p, s.volume_change, s.unit_cost_change, (1 + s.monthly_growth) ** (m - 1))["profit"]
                for m in range(1, s.months + 1))
        sensitivity.append({"price_change_pct": round(p * 100), "profit": round(t, 2)})

    # price rise needed to break even on a cost increase (when elasticity makes it solvable)
    return {"baseline": b, "scenario": c, "delta": delta, "sensitivity": sensitivity,
            "series": {"baseline": base_series, "scenario": scen_series},
            "assumptions": {k: getattr(s, k) for k in s.__dataclass_fields__}}
