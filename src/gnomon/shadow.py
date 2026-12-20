"""Operator-only counterfactual routing. Never changes the publication."""

import hashlib
import json
import sqlite3
import sys
import tomllib
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from decimal import Decimal

from .reader import read

OUTCOMES = ("action", "ongoing", "recovered", "irrelevant", "missed")
ERRORS = (
    OSError,
    sqlite3.Error,
    ValueError,
    KeyError,
    TypeError,
    ArithmeticError,
    RecursionError,
)


@contextmanager
def journal(root):
    folder = root / ".gnomon"
    folder.mkdir(mode=0o700, exist_ok=True)
    path = folder / "shadow.sqlite3"
    if folder.is_symlink() or path.is_symlink():
        raise OSError
    db = sqlite3.connect(path, timeout=1)
    try:
        with db:
            db.execute("""CREATE TABLE IF NOT EXISTS trial (
                day TEXT, metric TEXT, receipt TEXT, state TEXT, proposal TEXT,
                baseline INTEGER, interrupt INTEGER, outcome TEXT,
                active INTEGER, PRIMARY KEY(receipt,metric))""")
            yield db
    finally:
        db.close()


def decide(day, metric, signals, previous, limits):
    """Track the last proposed interruption per active driver and direction."""
    state, reasons = {}, []
    critical = []
    if metric["status"] != "ready":
        critical.append(metric["reason"])
    else:
        if "inactive_segment" in metric["warnings"]:
            critical.append("inactive_segment")
        current = Decimal(metric["comparison"]["current"])
        if "min_total" in limits and current < limits["min_total"]:
            critical.append("below_minimum")
        if "max_total" in limits and current > limits["max_total"]:
            critical.append("above_maximum")
        for segment, pct in signals.items():
            driver = "total" if segment is None else "segment"
            if pct is None:
                critical.append(driver + "_unknown_baseline")
                continue
            # Keep unpublished segment identities out of the operator output.
            key = (
                driver
                if segment is None
                else hashlib.sha256(segment.encode()).hexdigest()
            )
            value = Decimal(pct)
            direction = "up" if value > 0 else "down"
            prior = previous.get(key)
            if (
                segment is None
                and value < 0
                and limits.get("always_interrupt_declines")
            ):
                reason = "protected"
            elif not prior:
                reason = "new"
            elif prior["direction"] != direction:
                reason = "reversal"
            elif abs(value) >= abs(Decimal(prior["pct"])) + 10:
                reason = "worsening"
            elif (day - date.fromisoformat(prior["day"])).days >= 7:
                reason = "reminder"
            else:
                state[key] = prior
                continue
            state[key] = {"day": day.isoformat(), "pct": pct, "direction": direction}
            reasons.append(f"{driver}_{direction}_{reason}")
    if critical:
        level = "critical"
        state.clear()
    elif reasons:
        level = "investigate"
    else:
        level = "informational"
        reasons.append("ongoing" if state else "cleared" if previous else "quiet")
    return state, {
        "level": level,
        "reasons": critical + reasons,
        "baseline": metric["attention"],
        "would_interrupt": level != "informational",
    }


def guardrails(root, metrics):
    path = root / "shadow.toml"
    if path.is_symlink():
        raise ValueError
    if not path.exists():
        return {}
    limits = tomllib.loads(path.read_text(encoding="utf8"), parse_float=Decimal)
    for key, bounds in limits.items():
        if (
            key not in metrics
            or not isinstance(bounds, dict)
            or not bounds
            or bounds.keys() - {"min_total", "max_total", "always_interrupt_declines"}
            or type(bounds.get("always_interrupt_declines", False)) is not bool
            or any(
                type(v) not in (int, Decimal) or not Decimal(v).is_finite()
                for k, v in bounds.items()
                if k != "always_interrupt_declines"
            )
            or bounds.get("min_total", Decimal("-Infinity"))
            > bounds.get("max_total", Decimal("Infinity"))
        ):
            raise ValueError
    return limits


def record(root, report, signals):
    try:
        day = datetime.fromisoformat(report["published"]).date() - timedelta(days=1)
        limits = guardrails(root, report["metrics"])
        with journal(root) as db:
            previous = dict(
                db.execute(
                    "SELECT metric,state FROM trial WHERE active=1 AND day=?",
                    ((day - timedelta(days=1)).isoformat(),),
                )
            )
            # Latest close wins. A retry must not turn today's first signal into a repeat.
            db.execute(
                "UPDATE trial SET active=0 WHERE active=1 AND day=?", (day.isoformat(),)
            )
            for key, metric in report["metrics"].items():
                state, proposal = decide(
                    day,
                    metric,
                    signals[key],
                    json.loads(previous.get(key, "{}")),
                    limits.get(key, {}),
                )
                db.execute(
                    "INSERT INTO trial VALUES(?,?,?,?,?,?,?,NULL,1)",
                    (
                        day.isoformat(),
                        key,
                        report["receipt"],
                        json.dumps(state),
                        json.dumps(proposal),
                        proposal["baseline"],
                        proposal["would_interrupt"],
                    ),
                )
    except ERRORS:
        print(
            "Shadow comparison unavailable. Check shadow.toml and private storage. Keep all existing alerts.",
            file=sys.stderr,
        )


def review_shadow(root, label=None):
    try:
        report = read(root / "public/latest.json")
        with journal(root) as db:
            if label:
                receipt, metric, outcome = label
                if (
                    outcome not in OUTCOMES
                    or not db.execute(
                        "UPDATE trial SET outcome=? WHERE receipt=? AND metric=?",
                        (outcome, receipt, metric),
                    ).rowcount
                ):
                    return {"status": "invalid_label", "allowed": OUTCOMES}
            items = {
                key: {**json.loads(raw), "outcome": result}
                for key, raw, result in db.execute(
                    "SELECT metric,proposal,outcome FROM trial WHERE receipt=?",
                    (report.get("receipt"),),
                )
            }
            outcomes = {
                name: {"would_interrupt": n, "review_only": count - n}
                for name, count, n in db.execute("""SELECT outcome,count(*),sum(interrupt)
                            FROM trial WHERE active=1 AND outcome IS NOT NULL GROUP BY outcome""")
            }
            totals = db.execute("""SELECT count(*),coalesce(sum(baseline),0),coalesce(sum(interrupt),0),
                count(outcome),count(CASE WHEN interrupt=0 AND outcome IN ('action','missed') THEN 1 END)
                FROM trial WHERE active=1""").fetchone()
            return {
                "status": "current" if items else "no_current_comparison",
                "receipt": report.get("receipt"),
                "metrics": items,
                "feedback": outcomes,
                "history": dict(
                    zip(
                        (
                            "metric_days",
                            "baseline",
                            "would_interrupt",
                            "labelled",
                            "actionable_without_interruption",
                        ),
                        totals,
                        strict=True,
                    )
                ),
            }
    except ERRORS:
        return {"status": "shadow_unavailable"}
