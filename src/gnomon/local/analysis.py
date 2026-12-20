"""Compute fixed, additive weekly comparisons from completed business days."""

import csv
import math
import re
import sqlite3
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from statistics import mean

from ..models import historical_mean, seasonal_naive

DAYS = 56
NAME = re.compile(r"[a-zA-Z][a-zA-Z0-9_-]{0,47}")


class Hold(ValueError):
    """A publishable reason code, never a source value."""


def rows(source):
    if source.suffix == ".sqlite":
        db = sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA query_only=ON")
            yield from db.execute("SELECT day, segment, amount FROM daily")
        finally:
            db.close()
    elif source.suffix == ".csv":
        with source.open(encoding="utf-8-sig", newline="") as file:
            reader = csv.reader(file, strict=True)
            header = next(reader, [])
            if len(set(header)) != len(header) or not {
                "day",
                "segment",
                "amount",
            } <= set(header):
                raise Hold("invalid_columns")
            indexes = [header.index(key) for key in ("day", "segment", "amount")]
            for row in reader:
                if len(row) != len(header):
                    raise Hold("invalid_row")
                yield tuple(row[i] for i in indexes)
    else:
        raise Hold("unsupported_source")


def read_grid(source, segments, end):
    first = end - timedelta(days=DAYS - 1)
    grid = {key: {} for key in segments}
    for stamp, key, value in rows(source):
        try:
            day = date.fromisoformat(stamp)
            if day.isoformat() != stamp:
                raise ValueError
        except (TypeError, ValueError):
            raise Hold("invalid_date") from None
        if day > end:
            raise Hold("unclosed_period")
        if day < first:
            continue
        if key not in grid:
            raise Hold("unknown_segment")
        if day in grid[key]:
            raise Hold("duplicate_day")
        try:
            amount = Decimal(str(value))
            if (
                not amount.is_finite()
                or abs(amount) > 10**12
                or amount.as_tuple().exponent < -4
            ):
                raise ValueError
        except (InvalidOperation, ValueError):
            raise Hold("invalid_amount") from None
        grid[key][day] = amount
    if any(len(data) != DAYS for data in grid.values()):
        raise Hold("incomplete_history")
    return {k: [data[d] for d in sorted(data)] for k, data in grid.items()}


def compare(series):
    current = sum(series[-7:])
    previous = sum(series[-14:-7])
    delta = current - previous
    return dict(
        previous=float(previous),
        current=float(current),
        delta=float(delta),
        change_pct=round(float(100 * delta / previous), 4) if previous > 0 else None,
    )


def forecast(series):
    # Return weekly totals only. A daily last-value forecast would reveal a single row.
    methods = {"weekly_repeat": seasonal_naive, "expanding_mean": historical_mean}
    values = list(map(float, series))
    scores = {}
    for key, model in methods.items():
        errors = [
            abs(math.fsum(model(values[:i], 7, 7)) - math.fsum(values[i : i + 7]))
            for i in range(DAYS - 28, DAYS, 7)
        ]
        scores[key] = mean(errors)
    winner = min(scores, key=scores.get)
    return dict(
        model=winner,
        next_7_days_total=round(math.fsum(methods[winner](values, 7, 7)), 4),
        weekly_total_mae={k: round(v, 4) for k, v in scores.items()},
        folds=4,
        limitation="Historical selection scores on current snapshot. No vintage history or calibrated intervals.",
    )


def analyse(root, spec, end):
    if set(spec) - {"control"} != {
        "source",
        "unit",
        "segments",
        "publish_segments",
        "alert_pct",
    }:
        raise Hold("invalid_contract")
    keys = spec["segments"]
    threshold = spec["alert_pct"]
    if (
        not isinstance(keys, list)
        or not 1 <= len(keys) <= 100
        or not all(
            isinstance(k, str) and NAME.fullmatch(k) for k in [*keys, spec["unit"]]
        )
        or len(set(keys)) != len(keys)
        or type(spec["publish_segments"]) is not bool
        or type(threshold) not in (float, int)
        or not 0 < threshold <= 10000
    ):
        raise Hold("invalid_contract")
    grid = read_grid(root / spec["source"], keys, end)
    series = [sum(day) for day in zip(*grid.values())]
    if "control" in spec:
        source = (root / spec["control"]).resolve()
        if source.samefile(root / spec["source"]):
            raise Hold("control_reuses_source")
        totals = read_grid(source, ["total"], end)["total"]
        if totals != series:
            raise Hold("daily_reconciliation_failed")
    summary = compare(series)
    pct = summary["change_pct"]
    return dict(
        status="ready",
        unit=spec["unit"],
        through=end.isoformat(),
        previous_start=(end - timedelta(days=13)).isoformat(),
        current_start=(end - timedelta(days=6)).isoformat(),
        comparison=summary,
        daily_control="matched" if "control" in spec else "absent",
        alert_pct=threshold,
        attention=pct is None or abs(pct) >= threshold,
        contributions={key: compare(values)["delta"] for key, values in grid.items()}
        if spec["publish_segments"]
        else {},
        forecast=forecast(series),
    )
