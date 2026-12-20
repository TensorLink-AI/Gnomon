"""Compute fixed, additive weekly comparisons from completed business days."""

import csv
import sqlite3
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from statistics import mean

from .reader import LIMIT, NAME, amount_json, percentage

DAYS = 56


class Hold(ValueError):
    """A publishable reason code, never a source value."""


def rows(source):
    if source.suffix == ".sqlite":
        db = sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA query_only=ON")
            columns = {col[1].lower() for col in db.execute("PRAGMA table_info(daily)")}
            unit = "unit" if "unit" in columns else "NULL"
            counts = "contributors" if "contributors" in columns else "NULL"
            yield from db.execute(
                f"SELECT day,segment,amount,{unit},{counts} FROM daily"
            )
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
            for row in reader:
                if len(row) != len(header):
                    raise Hold("invalid_row")
                record = dict(zip(header, row))
                yield tuple(
                    record.get(k)
                    for k in ("day", "segment", "amount", "unit", "contributors")
                )
    else:
        raise Hold("unsupported_source")


def read_grid(source, segments, end, unit, minimum=0, require_unit=False):
    first = end - timedelta(days=DAYS - 1)
    grid = {key: {} for key in segments}
    for stamp, key, value, label, count in rows(source):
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
        if (require_unit or label is not None) and label != unit:
            raise Hold("unit_mismatch")
        if minimum and (
            not str(count).isascii()
            or not str(count).isdigit()
            or len(str(count)) > 12
            or int(count) < minimum
        ):
            raise Hold("small_group")
        if key not in grid:
            raise Hold("unknown_segment")
        if day in grid[key]:
            raise Hold("duplicate_day")
        try:
            if len(str(value)) > 64 or "_" in str(value):
                raise ValueError
            amount = Decimal(str(value))
            if (
                not amount.is_finite()
                or amount.copy_abs() > 10**12
                or amount.as_tuple().exponent < -4
            ):
                raise ValueError
        except (InvalidOperation, ValueError):
            raise Hold("invalid_amount") from None
        grid[key][day] = amount if amount else Decimal(0)
    # A complete fortnight suffices for comparisons even if older dates are missing.
    if any(
        any(end - timedelta(days=i) not in values for i in range(14))
        for values in grid.values()
    ):
        raise Hold("incomplete_history")
    return grid


def compare(series):
    current = sum(series[-7:])
    previous = sum(series[-14:-7])
    return {
        "previous": amount_json(previous),
        "current": amount_json(current),
        "delta": amount_json(current - previous),
        "change_pct": percentage(previous, current),
    }


def forecast(series):
    # Work in exact weekly totals. Each fold can see only earlier weeks.
    weeks = [sum(series[i : i + 7]) for i in range(0, DAYS, 7)]
    methods = {"weekly_repeat": lambda past: past[-1], "expanding_mean": mean}
    scores = {
        key: mean(abs(model(weeks[:i]) - weeks[i]) for i in range(4, 8))
        for key, model in methods.items()
    }
    winner = min(scores, key=scores.get)
    return {
        "model": winner,
        "next_7_days_total": amount_json(round(methods[winner](weeks), 4)),
        "weekly_total_mae": {k: amount_json(round(v, 4)) for k, v in scores.items()},
        "folds": 4,
        "candidates": {
            key: amount_json(round(model(weeks), 4)) for key, model in methods.items()
        },
        "sparse_history": sum(w != 0 for w in weeks) < 4,
        "limitation": LIMIT,
    }


def analyse(root, spec, end, signals=None):
    if set(spec) - {
        "control",
        "require_control",
        "segment_alert_pct",
        "min_active_days",
        "min_contributors",
        "require_unit",
        "segment_control",
    } != {
        "source",
        "unit",
        "segments",
        "publish_segments",
        "alert_pct",
    }:
        raise Hold("invalid_contract")
    keys = spec["segments"]
    threshold = spec["alert_pct"]
    segment_limit = spec.get(
        "segment_alert_pct", threshold if spec["publish_segments"] else None
    )
    minimum = spec.get("min_active_days", 0)
    if (
        type(spec.get("require_unit", False)) is not bool
        or type(spec.get("min_contributors", 0)) is not int
        or spec.get("min_contributors", 0) < 0
        or type(spec.get("require_control", False)) is not bool
        or type(minimum) is not int
        or not 0 <= minimum <= 7
        or (
            segment_limit is not None
            and (
                type(segment_limit) not in (int, float)
                or not 0 < segment_limit <= 10000
            )
        )
        or not isinstance(keys, list)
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
    if spec.get("require_control") and "control" not in spec:
        raise Hold("control_required")
    checked = spec.get("require_unit", False)
    grid = read_grid(
        root / spec["source"],
        keys,
        end,
        spec["unit"],
        spec.get("min_contributors", 0),
        checked,
    )
    days = sorted(set.intersection(*(set(v) for v in grid.values())))
    values = {k: [v[d] for d in days] for k, v in grid.items()}
    series = [sum(day) for day in zip(*values.values())]
    if "control" in spec:
        source = (root / spec["control"]).resolve()
        if source.samefile(root / spec["source"]):
            raise Hold("control_reuses_source")
        totals = read_grid(source, ["total"], end, spec["unit"], require_unit=checked)[
            "total"
        ]
        if any(totals.get(d) != value for d, value in zip(days, series)):
            raise Hold("daily_reconciliation_failed")
    if "segment_control" in spec:
        check = root / spec["segment_control"]
        if check.samefile(root / spec["source"]):
            raise Hold("control_reuses_source")
        if read_grid(check, keys, end, spec["unit"], require_unit=checked) != grid:
            raise Hold("segment_reconciliation_failed")
    summary = compare(series)
    pct = summary["change_pct"]
    warnings = []
    if pct is None or abs(Decimal(str(pct))) >= Decimal(str(threshold)):
        warnings.append("total_change")
        if signals is not None:
            signals[None] = pct
    details = {}
    for key, v in values.items():
        old, new = v[-14:-7], v[-7:]
        shift = percentage(sum(old), sum(new))
        if minimum and any(sum(x != 0 for x in week) < minimum for week in (old, new)):
            raise Hold("insufficient_activity")
        if not any(old) or not any(new):
            warnings.append("inactive_segment")
        if segment_limit is not None and (
            (shift is None and sum(old) != sum(new))
            or (
                shift is not None
                and abs(Decimal(str(shift))) >= Decimal(str(segment_limit))
            )
        ):
            warnings.append("segment_change")
            if signals is not None:
                signals[key] = shift
        if spec["publish_segments"]:
            details[key] = {
                "days_lower": sum(b < a for a, b in zip(old, new)),
                "days_higher": sum(b > a for a, b in zip(old, new)),
            }
    return {
        "status": "ready",
        "unit": spec["unit"],
        "through": end.isoformat(),
        "previous_start": (end - timedelta(days=13)).isoformat(),
        "current_start": (end - timedelta(days=6)).isoformat(),
        "comparison": summary,
        "segment_control": "matched" if "segment_control" in spec else "absent",
        "daily_control": "matched" if "control" in spec else "absent",
        "alert_pct": threshold,
        "attention": bool(warnings),
        "warnings": sorted(set(warnings)),
        "contributions": {k: compare(values[k])["delta"] for k in details},
        "segment_days": details,
        "forecast": forecast(series)
        if len(series) == DAYS
        and ("inactive_segment" not in warnings or "segment_control" in spec)
        else None,
    }
