"""Let a decision card learn from the settled record of earlier cards.

A card states an expected saving from expediting. Settlement later records what
expediting would really have saved. This module reads those pairs back from the
ledger, as of the new decision's time, and corrects a new card's stated saving
to what cards with a similar stated saving actually delivered. The correction
is an isotonic (order-preserving) regression of realised saving on stated
saving: it assumes only that a higher stated saving should not mean a lower
real one, and has no tuning knobs.

Nothing here looks ahead. An earlier card counts only if it was made at or
before the new decision's as-of time and its settlement was already available
then. With too few such cards the new card is left as it was.
"""

from __future__ import annotations

from datetime import datetime

from .decision_card import CARD_KIND
from .forecast_adapter import ForecastAdapterError
from .settlement import SETTLEMENT_KIND

MEMORY_KIND = "card_memory/1"
MEMORY_RULE = "expedite when the saving earlier cards delivered at this stated level exceeds the expedite cost C"


def isotonic_fit(pairs: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Order-preserving fit of y on x. Returns (upper x of the step, fitted y), ascending."""
    by_x: dict[float, list[float]] = {}
    for x, y in pairs:
        total = by_x.setdefault(float(x), [0.0, 0.0])
        total[0] += float(y)
        total[1] += 1.0
    blocks: list[list[float]] = []            # [sum of y, count, upper x]
    for x in sorted(by_x):
        blocks.append([by_x[x][0], by_x[x][1], x])
        while len(blocks) > 1 and blocks[-2][0] / blocks[-2][1] > blocks[-1][0] / blocks[-1][1]:
            total, count, upper = blocks.pop()
            blocks[-1] = [blocks[-1][0] + total, blocks[-1][1] + count, upper]
    return [(upper, total / count) for total, count, upper in blocks]


def fitted_value(fit: list[tuple[float, float]], x: float) -> float:
    """The fitted y at x: the first step whose upper x reaches x, or the last step beyond it."""
    if not fit:
        raise ForecastAdapterError("an empty fit has no value")
    for upper, value in fit:
        if x <= upper:
            return value
    return fit[-1][1]


def _instant(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def saving_record(ledger, *, as_of: str, cost_file_sha256: str, subject: dict | None = None) -> list[tuple[float, float]]:
    """(stated saving, realised saving) for earlier cards settled under one cost file, visible at `as_of`.

    `subject` keeps only cards whose subject carries those exact values, so two
    policies sharing a ledger do not read each other's record.
    """
    cutoff, record = _instant(as_of), []
    for decision in ledger.decisions_as_of(CARD_KIND, source_as_of=as_of):
        inputs, policy = decision.get("inputs") or {}, decision.get("policy") or {}
        if (policy.get("cost_file") or {}).get("sha256") != cost_file_sha256 or _instant(inputs["as_of"]) > cutoff:
            continue
        if subject and any((inputs.get("subject") or {}).get(key) != value for key, value in subject.items()):
            continue
        settled = [o["outcome"] for o in decision["outcomes"] if o["outcome"].get("kind") == SETTLEMENT_KIND]
        if not settled:
            continue
        outcome = settled[-1]
        realised = outcome["cost_if_wait"] - (outcome["cost_if_expedite"] - outcome["cost_file"]["C"])
        record.append((decision["action"]["estimates"]["expected_saving_from_expedite"], realised))
    return record


def apply_memory(card: dict, record: list[tuple[float, float]], *, min_records: int = 100) -> dict:
    """A copy of the card, re-decided on what earlier cards with a similar stated saving delivered."""
    if not isinstance(card, dict) or card.get("kind") != CARD_KIND:
        raise ForecastAdapterError("not a decision_card/1 card")
    stated = card["estimates"]["expected_saving_from_expedite"]
    memory = {"kind": MEMORY_KIND, "records": len(record), "min_records": min_records, "stated_saving": stated}
    if len(record) < min_records:
        return {**card, "memory": {**memory, "used": False, "reason": "too few settled cards to learn from"}}
    corrected = fitted_value(isotonic_fit(record), stated)
    cost = card["cost_file"]["C"]
    return {**card, "rule": MEMORY_RULE, "action": "expedite" if corrected > cost else "wait",
            "memory": {**memory, "used": True, "corrected_saving": corrected,
                       "method": "isotonic regression of realised saving on stated saving"}}
