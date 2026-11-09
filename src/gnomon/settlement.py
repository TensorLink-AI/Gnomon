"""Settle an expedite-or-wait decision against what actually happened.

A buyer with an open order chooses to expedite it or wait. Expediting pulls the
order's actual receipt forward by K periods at a cost C; every unit of demand
that goes unserved costs S. Settlement replays stock through the periods after
the decision twice, once per action, using the realised demand and receipts,
and prices both. The replay is deterministic and uses no forecast.

The result is evidence about a past decision. It authorizes nothing, and the
cost of the action not taken is a constructed counterfactual: the realised
receipt moved in time, with everything else held as it happened.
"""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import math

from .forecast_adapter import ForecastAdapterError

SETTLEMENT_KIND = "expedite_settlement/1"
ACTIONS = ("expedite", "wait")


def _finite(value, field: str, *, minimum: float | None = 0.0) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ForecastAdapterError(f"settlement field must be a finite number: {field}")
    if minimum is not None and value < minimum:
        raise ForecastAdapterError(f"settlement field must be at least {minimum:g}: {field}")
    return float(value)


@dataclass(frozen=True)
class CostFile:
    """K, C and S, tied to the exact text they were read from."""
    name: str
    pull_forward_periods: int     # K: periods an expedited receipt arrives earlier
    expedite_cost: float          # C: cost of expediting one order
    stockout_cost: float          # S: cost per unit short, after division by the replay's scale
    sha256: str

    @classmethod
    def from_text(cls, name: str, text: str, values: dict) -> "CostFile":
        """`values` is `text` parsed by the caller (Gnomon carries no YAML dependency)."""
        missing = [key for key in ("K", "C", "S") if key not in values]
        if missing:
            raise ForecastAdapterError("cost file is missing: " + ", ".join(missing))
        k = values["K"]
        if isinstance(k, bool) or not isinstance(k, int) or k < 1:
            raise ForecastAdapterError("cost file K must be a whole number of periods, at least 1")
        return cls(name=name, pull_forward_periods=k, expedite_cost=_finite(values["C"], "C"),
                   stockout_cost=_finite(values["S"], "S"), sha256=sha256(text.encode("utf-8")).hexdigest())

    def reference(self) -> dict:
        return {"name": self.name, "sha256": self.sha256, "K": self.pull_forward_periods,
                "C": self.expedite_cost, "S": self.stockout_cost}


@dataclass(frozen=True)
class Period:
    """One period after the decision, as it actually happened."""
    demand: float
    receipts: float = 0.0
    adjustment: float = 0.0       # stock gained or lost outside receipts and demand; may be negative

    def __post_init__(self):
        _finite(self.demand, "period.demand")
        _finite(self.receipts, "period.receipts")
        _finite(self.adjustment, "period.adjustment", minimum=None)


@dataclass(frozen=True)
class Replay:
    """Opening stock and the realised periods that follow the decision, oldest first."""
    opening_stock: float
    periods: tuple[Period, ...]
    scored_periods: int = 1       # shortage is counted in this many leading periods
    scale: float = 1.0            # units short are divided by this before S is applied

    def __post_init__(self):
        _finite(self.opening_stock, "opening_stock")
        if not self.periods or not all(isinstance(p, Period) for p in self.periods):
            raise ForecastAdapterError("a replay needs at least one Period")
        if isinstance(self.scored_periods, bool) or not isinstance(self.scored_periods, int) \
                or not 1 <= self.scored_periods <= len(self.periods):
            raise ForecastAdapterError("scored_periods must be between 1 and the number of periods")
        if _finite(self.scale, "scale") <= 0:
            raise ForecastAdapterError("scale must be above zero")


def expedited_receipts(replay: Replay, pull_forward_periods: int) -> tuple[float, ...]:
    """Receipts per period if the first realised receipt had come `pull_forward_periods` earlier.

    The receipt never arrives before the first period after the decision. If no
    period shows a receipt, expediting changes nothing that this replay can see.
    """
    receipts = [period.receipts for period in replay.periods]
    first = next((i for i, quantity in enumerate(receipts) if quantity > 0), None)
    if first is None:
        return tuple(receipts)
    target = max(0, first - pull_forward_periods)
    if target != first:
        receipts[target] += receipts[first]
        receipts[first] = 0.0
    return tuple(receipts)


def units_short(replay: Replay, receipts: tuple[float, ...] | None = None) -> float:
    """Demand left unserved over the scored periods, given a receipt schedule."""
    receipts = tuple(p.receipts for p in replay.periods) if receipts is None else receipts
    stock, short = replay.opening_stock, 0.0
    for period, received in list(zip(replay.periods, receipts))[:replay.scored_periods]:
        available = max(0.0, stock + received + period.adjustment)
        served = min(available, period.demand)
        short += period.demand - served
        stock = available - served
    return short


def settle(action: str, replay: Replay, costs: CostFile) -> dict:
    """Price one decision. Both actions are replayed so the cost not incurred is on record too."""
    if action not in ACTIONS:
        raise ForecastAdapterError("action must be one of: " + ", ".join(ACTIONS))
    short = {"wait": units_short(replay),
             "expedite": units_short(replay, expedited_receipts(replay, costs.pull_forward_periods))}
    stockout = {a: costs.stockout_cost * short[a] / replay.scale for a in ACTIONS}
    total = {"wait": stockout["wait"], "expedite": costs.expedite_cost + stockout["expedite"]}
    return {"kind": SETTLEMENT_KIND, "action": action,
            "units_short": short[action], "scale": replay.scale,
            "expedite_cost": costs.expedite_cost if action == "expedite" else 0.0,
            "stockout_cost": stockout[action], "total_cost": total[action],
            "units_short_if_wait": short["wait"], "units_short_if_expedite": short["expedite"],
            "cost_if_wait": total["wait"], "cost_if_expedite": total["expedite"],
            "scored_periods": replay.scored_periods, "cost_file": costs.reference(),
            "action_authorized": False,
            "meaning": "replayed cost of a past decision; the other action's cost is a constructed counterfactual"}


def settle_decision(ledger, decision_id: str, replay: Replay, costs: CostFile, *, source_available_at: str) -> dict:
    """Settle a recorded decision and append the result to it as an outcome.

    The decision must name the cost file it was made under, and that file must
    be the one used here. `source_available_at` is when the realised periods
    became known; the ledger hides the outcome from any earlier as-of read.
    """
    decision = ledger.decision(decision_id)
    action = (decision.get("action") or {}).get("action")
    recorded = ((decision.get("policy") or {}).get("cost_file") or {}).get("sha256")
    if recorded != costs.sha256:
        raise ForecastAdapterError("decision was made under a different cost file than the one given for settlement",
                                   details={"decision_cost_file_sha256": recorded, "settlement_cost_file_sha256": costs.sha256})
    result = settle(action, replay, costs)
    outcome_id = ledger.append_decision_outcome(decision_id, outcome=result, source_available_at=source_available_at)
    return {**result, "decision_id": decision_id, "outcome_id": outcome_id}
