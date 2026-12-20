"""Local point forecasts. Adapted from TensorLink-AI/ep 5e8856d (Apache-2.0).

Regular UTC grids, matched folds and dated scoring only. This module is
excluded from the public reader image.
"""

import csv
import itertools
import json
import os
from datetime import UTC, datetime, timedelta
from decimal import Decimal, DecimalException
from statistics import mean, median

from .reader import amount_json, fingerprint


class SeriesError(ValueError):
    """Safe failure reason without private data."""


def instant(value):
    if len(value) == 10:
        return datetime.strptime(value, "%Y-%m-%d").replace(tzinfo=UTC)
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        raise ValueError
    return stamp.astimezone(UTC)


def number(value):
    result = Decimal(str(value))
    if (
        not result.is_finite()
        or result.copy_abs() > 10**15
        or result.as_tuple().exponent < -10
    ):
        raise ValueError
    return result


def series(path, time, target, args):
    with path.open(encoding="utf-8-sig", newline="") as file:
        rows = csv.DictReader(file, strict=True)
        fields = rows.fieldnames or []
        if (
            time == target
            or len(fields) != len(set(fields))
            or not {time, target} <= set(fields)
        ):
            raise ValueError
        times, values = [], []
        for row in rows:
            if (
                None in row
                or None in row.values()
                or row.get("series", args.series) != args.series
                or row.get("unit", args.unit) != args.unit
            ):
                raise ValueError
            times.append(instant(row[time]))
            values.append(number(row[target]))
    return times, values


def predict(history, horizon, season):
    result = {
        "last_value": [history[-1]] * horizon,
        "trailing_median": [median(history[-7:])] * horizon,
    }
    if season:
        result["seasonal_naive"] = [
            history[-season + i % season] for i in range(horizon)
        ]
    return result


def errors(predictions, actual):
    return {
        name: amount_json(
            round(
                mean(abs(number(p) - y) for p, y in zip(path, actual, strict=True)), 10
            )
        )
        for name, path in predictions.items()
    }


def forecast(args):
    h, s, n = args.horizon, args.season, args.folds
    times, y = series(args.path, args.time, args.target, args)
    if not (
        1 <= h <= 10000 and 1 <= n <= 100 and 0 <= s and len(y) >= n * h + max(7, s)
    ):
        raise SeriesError("invalid_horizon_or_insufficient_history")
    step = times[1] - times[0]
    if step <= timedelta(0) or any(b - a != step for a, b in itertools.pairwise(times)):
        raise SeriesError("irregular_or_unordered_timestamps")
    folds = []
    for i in range(len(y) - n * h, len(y), h):
        forecasts = predict(y[:i], h, s)
        folds.append(
            {
                "origin": times[i - 1].isoformat(),
                "through": times[i + h - 1].isoformat(),
                "mae": errors(forecasts, y[i : i + h]),
            }
        )
    predictions = {k: list(map(amount_json, v)) for k, v in predict(y, h, s).items()}
    report = {
        "format": "gnomon.series.v1",
        "time": args.time,
        "target": args.target,
        "series": args.series,
        "unit": args.unit,
        "season": s,
        "history_hash": fingerprint(
            [times[0].isoformat(), times[-1].isoformat(), list(map(amount_json, y))]
        ),
        "origin": times[-1].isoformat(),
        "dates": [(times[-1] + i * step).isoformat() for i in range(1, h + 1)],
        "backtest": folds,
        "mae": {
            k: amount_json(round(mean(Decimal(f["mae"][k]) for f in folds), 10))
            for k in predictions
        },
        "predictions": predictions,
    }
    if args.external:
        with args.external.open(encoding="utf-8-sig", newline="") as file:
            reader = csv.DictReader(file, strict=True)
            fields = reader.fieldnames or []
            if len(fields) != 6 or set(fields) != {
                "model",
                "origin",
                "time",
                "series",
                "unit",
                "prediction",
            }:
                raise SeriesError("invalid_external_columns")
            rows = list(reader)
        if (
            not rows
            or [instant(r["time"]).isoformat() for r in rows] != report["dates"]
        ):
            raise SeriesError("external_dates_mismatch")
        model = rows[0]["model"]
        if (
            not model
            or not model.strip()
            or model in predictions
            or any(
                None in r
                or r["model"] != model
                or r["series"] != args.series
                or r["unit"] != args.unit
                or instant(r["origin"]).isoformat() != report["origin"]
                for r in rows
            )
        ):
            raise SeriesError("external_identity_mismatch")
        predictions[model] = [amount_json(number(r["prediction"])) for r in rows]
        report["external_model"] = model
    report["receipt"] = fingerprint(report)
    return report


def score(args):
    batch = json.loads(args.path.read_bytes())
    receipt = batch.pop("receipt")
    if (
        batch["format"] != "gnomon.series.v1"
        or receipt != fingerprint(batch)
        or args.series != batch["series"]
        or args.unit != batch["unit"]
    ):
        raise SeriesError("receipt_or_identity_mismatch")
    times, y = series(args.actuals, batch["time"], batch["target"], args)
    if [t.isoformat() for t in times] != batch["dates"]:
        raise SeriesError("actual_dates_mismatch")
    return {
        "receipt": receipt,
        "series": args.series,
        "unit": args.unit,
        "origin": batch["origin"],
        "observations": len(y),
        "mae": errors(batch["predictions"], y),
    }


def run(args):
    try:
        if not args.series.strip() or not args.unit.strip():
            raise SeriesError("missing_series_or_unit")
        result = forecast(args) if args.mode == "forecast" else score(args)
    except SeriesError as exc:
        print(json.dumps({"status": "withheld", "reason": str(exc)}))
        return 2
    except (
        ValueError,
        DecimalException,
        KeyError,
        IndexError,
        TypeError,
        OverflowError,
        AttributeError,
        csv.Error,
        RecursionError,
    ):
        print(
            json.dumps(
                {
                    "status": "withheld",
                    "reason": "Check series identity, columns, timestamps, values, history length and forecast receipt.",
                }
            )
        )
        return 2
    content = json.dumps(result, indent=2)
    if args.mode == "forecast" and args.out:
        if args.out.resolve().parent.name == "public":
            print(
                json.dumps({"status": "withheld", "reason": "private_output_required"})
            )
            return 2
        with open(
            args.out,
            "x",
            encoding="utf8",
            opener=lambda path, flags: os.open(path, flags, 0o600),
        ) as file:
            file.write(content + "\n")
    print(content)
    return 0
