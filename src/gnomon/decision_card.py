"""A decision card: the expected cost of expediting an open order against waiting.

The card takes one demand forecast for the period before the order is due, the
stock on hand, how likely the delivery is to miss that period, and a cost file.
It works out the chance of running short, the expected shortfall, and the
expected cost of each action, and names the cheaper one. Recording it writes a
ledger decision that cites the forecast execution and the exact cost file, so
settlement can later price it under the same costs.

The forecast must be a single-step marginal distribution for the whole period
at risk. The card never combines quantiles across steps: that would treat
dependent periods as independent. A card recommends; it authorizes nothing.
"""

from __future__ import annotations

from datetime import datetime
import math

from .forecast_adapter import ForecastAdapterError
from .settlement import CostFile

CARD_KIND = "decision_card/1"


def _curve(quantiles: dict) -> list[tuple[float, float]]:
    """(level, value) pairs in level order, checked."""
    try:
        curve = sorted((float(level), float(value)) for level, value in quantiles.items())
    except (TypeError, ValueError, AttributeError):
        raise ForecastAdapterError("card quantiles must map probability levels to numbers") from None
    if len(curve) < 2 or any(not 0 < level < 1 or not math.isfinite(value) for level, value in curve):
        raise ForecastAdapterError("a card needs at least two finite quantiles at levels strictly between 0 and 1")
    if any(b[1] < a[1] for a, b in zip(curve, curve[1:])):
        raise ForecastAdapterError("card quantiles must not decrease as the level rises")
    return curve


def exceedance_probability(quantiles: dict, threshold: float) -> float:
    """P(value > threshold), reading the quantiles as a quantile function.

    Straight lines join neighbouring levels. Below the lowest level the function
    is flat at the lowest value, and above the highest it is flat at the highest.
    """
    curve = _curve(quantiles)
    mass = curve[0][0] * (curve[0][1] > threshold) + (1 - curve[-1][0]) * (curve[-1][1] > threshold)
    for (ua, xa), (ub, xb) in zip(curve, curve[1:]):
        if xa > threshold:
            mass += ub - ua
        elif xb > threshold:
            mass += (ub - ua) * (xb - threshold) / (xb - xa)
    return min(1.0, max(0.0, mass))


def expected_excess(quantiles: dict, threshold: float, cap: float | None = None) -> float:
    """E[min(max(value - threshold, 0), cap)] under the same reading; cap=None means no cap."""
    if cap is not None and (not math.isfinite(cap) or cap < 0):
        raise ForecastAdapterError("cap must be a finite number, zero or above")
    curve = _curve(quantiles)

    def excess(x: float) -> float:
        over = max(x - threshold, 0.0)
        return over if cap is None else min(over, cap)

    def area(x: float) -> float:        # integral of excess from -infinity to x
        over = max(x - threshold, 0.0)
        if cap is None or over <= cap:
            return over * over / 2
        return cap * cap / 2 + cap * (over - cap)

    total = curve[0][0] * excess(curve[0][1]) + (1 - curve[-1][0]) * excess(curve[-1][1])
    for (ua, xa), (ub, xb) in zip(curve, curve[1:]):
        total += (ub - ua) * (excess(xa) if xb == xa else (area(xb) - area(xa)) / (xb - xa))
    return total


def _instant(value, field: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00")) if isinstance(value, str) else None
    except ValueError:
        parsed = None
    if parsed is None or parsed.tzinfo is None:
        raise ForecastAdapterError(f"{field} must be an ISO timestamp with a timezone")
    return parsed


def _number(value, field: str, *, low: float = 0.0, high: float | None = None) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) \
            or value < low or (high is not None and value > high):
        bounds = f"at least {low:g}" if high is None else f"between {low:g} and {high:g}"
        raise ForecastAdapterError(f"{field} must be a finite number {bounds}")
    return float(value)


def build_card(*, as_of: str, subject: dict, forecast_execution_id: str, forecast_cutoff: str, quantiles: dict,
               stock_on_hand: float, order_quantity: float, costs: CostFile,
               p_no_receipt: float, p_receipt_shifts_in: float, scale: float = 1.0) -> dict:
    """Compare expediting with waiting for one open order.

    as_of                when the decision is made; the forecast must not be later than this
    quantiles            marginal quantiles of demand over the period before the order is due
    p_no_receipt         chance nothing arrives in that period if the buyer waits
    p_receipt_shifts_in  chance that expediting, and only expediting, brings the receipt into that
                         period; it cannot exceed p_no_receipt
    scale                units short are divided by this before the stockout cost is applied
    """
    if _instant(forecast_cutoff, "forecast_cutoff") > _instant(as_of, "as_of"):
        raise ForecastAdapterError("the forecast was made after the decision's as-of time; a card may not use it",
                                   details={"as_of": as_of, "forecast_cutoff": forecast_cutoff})
    if not isinstance(forecast_execution_id, str) or not forecast_execution_id:
        raise ForecastAdapterError("a card must cite the forecast execution it used")
    stock = _number(stock_on_hand, "stock_on_hand")
    quantity = _number(order_quantity, "order_quantity")
    scale = _number(scale, "scale")
    if scale <= 0:
        raise ForecastAdapterError("scale must be above zero")
    p_none = _number(p_no_receipt, "p_no_receipt", high=1.0)
    p_shift = _number(p_receipt_shifts_in, "p_receipt_shifts_in", high=1.0)
    if p_shift > p_none + 1e-12:
        raise ForecastAdapterError("p_receipt_shifts_in cannot exceed p_no_receipt")

    shortfall = expected_excess(quantiles, stock)
    recoverable = expected_excess(quantiles, stock, cap=quantity)
    cost_wait = p_none * costs.stockout_cost * shortfall / scale
    saving = p_shift * costs.stockout_cost * recoverable / scale
    cost_expedite = costs.expedite_cost + cost_wait - saving
    return {
        "kind": CARD_KIND, "as_of": as_of, "subject": subject,
        "forecast": {"execution_id": forecast_execution_id, "cutoff": forecast_cutoff, "levels": len(quantiles)},
        "inputs": {"stock_on_hand": stock, "order_quantity": quantity, "scale": scale,
                   "p_no_receipt": p_none, "p_receipt_shifts_in": p_shift},
        "estimates": {"p_demand_exceeds_stock": exceedance_probability(quantiles, stock),
                      "p_stockout_if_wait": p_none * exceedance_probability(quantiles, stock),
                      "expected_shortfall_if_no_receipt": shortfall,
                      "expected_shortfall_expedite_can_cover": recoverable,
                      "expected_cost_wait": cost_wait, "expected_cost_expedite": cost_expedite,
                      "expected_saving_from_expedite": saving},
        "cost_file": costs.reference(),
        "rule": "expedite when the expected saving exceeds the expedite cost C; otherwise wait",
        "action": "expedite" if saving > costs.expedite_cost else "wait",
        "action_authorized": False,
        "meaning": "a recommendation from stated inputs; expected costs assume no shortage when a receipt arrives",
    }


def record_card(ledger, card: dict) -> str:
    """Write the card as a ledger decision citing its forecast execution. Returns the decision id."""
    if not isinstance(card, dict) or card.get("kind") != CARD_KIND:
        raise ForecastAdapterError("not a decision_card/1 card")
    return ledger.record_decision(
        execution_ids=[card["forecast"]["execution_id"]],
        policy={"kind": CARD_KIND, "rule": card["rule"], "cost_file": card["cost_file"]},
        inputs={"kind": CARD_KIND, "as_of": card["as_of"], "subject": card["subject"],
                "forecast": card["forecast"], **card["inputs"]},
        action={"action": card["action"], "action_authorized": False, "estimates": card["estimates"],
                **({"memory": card["memory"]} if "memory" in card else {})})
