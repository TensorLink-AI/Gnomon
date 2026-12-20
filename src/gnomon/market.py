"""As-of hourly closes and optional pinned local Cascade Market inference."""

import csv
import hashlib
import itertools
import json
import math
import re
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from .reader import amount_json, fingerprint
from .series import instant, number, unique_keys

HOUR = timedelta(hours=1)
WEIGHTS = "f6f28bd3ce7419fe1512a46b01341227e39421500ccbc1706233efad924bf00d"
FILES = {
    "model.safetensors": WEIGHTS,
    "marketcast_meta.json": "834fcff0d1a61e1aa2a3a741d70b58909ffbeee196d7f916a11ffcd051c7f49d",
    "config.json": "0cdf44b8ea981191de53078e0a5ecbbd437046bd939a546d5dbe17868f71281f",
}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def vintages(path, symbol, asof):
    """Each bar's time is the exclusive end. Resolve revisions at decision time."""
    selected = {}
    with path.open(encoding="utf-8-sig", newline="") as f:
        rows = csv.DictReader(f, strict=True)
        require(
            sorted(rows.fieldnames or [])
            == ["available_at", "close", "symbol", "time"],
            "invalid columns",
        )
        for row in rows:
            available = instant(row["available_at"])
            if available > asof or row["symbol"] != symbol:
                continue
            t = instant(row["time"])
            require(t <= available and None not in row, "invalid release")
            close = number(row["close"])
            require(close > 0, "invalid close")
            bucket = selected.setdefault(t, {})
            require(available not in bucket, "duplicate vintage")
            bucket[available] = close
    return selected


def read_bars(path, symbol, asof, calendar=None):
    selected = vintages(path, symbol, asof)
    if calendar is None:
        end = asof.replace(minute=0, second=0, microsecond=0)
        require(selected and max(selected) == end, "missing latest bar")
        grid = sorted(selected)
        require(all(t == end - HOUR * i for i, t in enumerate(reversed(grid))), "gap")
        future = [end + HOUR * i for i in range(1, 49)]
    else:
        # Explicit close times, including breaks and holidays. Never synthesize bars.
        calendar = [instant(line) for line in calendar.read_text().splitlines()]
        require(
            calendar == sorted(set(calendar))
            and all(b - a >= HOUR for a, b in itertools.pairwise(calendar)),
            "calendar order",
        )
        grid = [t for t in calendar if t <= asof]
        future = [t for t in calendar if t > asof][:48]
        require(grid == sorted(selected) and len(future) == 48, "calendar coverage")
    require(len(grid) >= 48, "short history")
    bars = [(t, max(selected[t]), selected[t][max(selected[t])]) for t in grid[-2048:]]
    return bars, future


def sessions(ends):
    # MarketCast session_rows convention, evaluated at hourly block starts.
    zone = ZoneInfo("America/New_York")
    rows = []
    for end in ends:
        t = (end - HOUR).astimezone(zone)
        minutes = t.hour * 60 + t.minute
        rows.append(
            [t.weekday() >= 5, t.hour == 17, t.weekday() < 5 and 570 <= minutes < 960]
        )
    return rows


def cascade(directory, bars, future):
    for name, expected in FILES.items():
        with (directory / name).open("rb") as f:
            require(
                hashlib.file_digest(f, "sha256").hexdigest() == expected,
                "checkpoint mismatch",
            )
    import numpy as np
    import timestral

    model = timestral.TimestralForecaster.from_pretrained(
        str(directory.resolve()), device="cpu", max_context=2048
    )
    context = np.array([[float(bar[2]) for bar in bars]])
    flags = np.array(sessions([bar[0] for bar in bars] + future), dtype=float).T[None]
    result = model.forecast(
        context,
        48,
        known_covariates=flags,
        symmetric_averaging=True,
        clip_nonnegative=True,
    )
    q = result.quantiles
    if hasattr(q, "detach"):
        q = q.detach().cpu().numpy()
    q = np.asarray(q)
    require(
        q.shape == (1, 1, 48, 21)
        and np.isfinite(q).all()
        and (np.diff(q, axis=-1) >= 0).all()
        and (q > 0).all(),
        "invalid quantiles",
    )
    levels = list(model.quantile_levels)
    return {
        name: q[0, 0, :, levels.index(p)].tolist()
        for name, p in (("p10", 0.1), ("p50", 0.5), ("p90", 0.9))
    }


def snapshot(symbol, asof, bars, future, checkpoint=None):
    require(
        asof <= datetime.now(UTC) and bars[-1][0] <= asof < future[0], "invalid cutoff"
    )
    require(
        len(future) == 48 and all(t <= a <= asof and number(v) > 0 for t, a, v in bars),
        "unavailable history",
    )
    require(
        all(
            b - a >= HOUR for a, b in itertools.pairwise([r[0] for r in bars] + future)
        ),
        "unordered bars",
    )
    require(re.fullmatch(r"[a-zA-Z0-9:_-]{1,36}", symbol), "invalid symbol")
    model = "last_value"
    paths = {"p50": [float(bars[-1][2])] * 48}
    if checkpoint:
        require(asof.timestamp() > 1791504000, "pretraining overlap")
        model = "cascade-market-u191"
        paths = cascade(checkpoint, bars, future)
    report = {
        "format": "gnomon.market.v1",
        "symbol": symbol,
        "as_of": asof.isoformat(),
        "origin": bars[-1][0].isoformat(),
        "model": model,
        "weights": WEIGHTS if checkpoint else None,
        "input_hash": fingerprint(
            [(t.isoformat(), a.isoformat(), amount_json(v)) for t, a, v in bars]
        ),
        "dates": [d.isoformat() for d in future],
        "close": float(bars[-1][2]),
        **paths,
        "created": datetime.now(UTC).isoformat(),
    }
    report["receipt"] = fingerprint(report)
    return report


def load(path, pin):
    report = json.loads(path.read_bytes(), object_pairs_hook=unique_keys)
    require(
        report.pop("receipt") == pin == fingerprint(report)
        and report["format"] == "gnomon.market.v1",
        "pin mismatch",
    )
    expected = {
        "format",
        "symbol",
        "as_of",
        "origin",
        "model",
        "weights",
        "input_hash",
        "dates",
        "close",
        "p50",
        "created",
    }
    native = report["model"] == "cascade-market-u191"
    if native:
        expected.update(("p10", "p90"))
    require(
        report.keys() == expected
        and (native or report["model"] == "last_value")
        and report["weights"] == (WEIGHTS if native else None),
        "unexpected fields",
    )
    require(
        re.fullmatch(r"[a-zA-Z0-9:_-]{1,36}", report["symbol"])
        and re.fullmatch("[a-f0-9]{64}", report["input_hash"]),
        "invalid identity",
    )
    times = [instant(d) for d in report["dates"]]
    origin = instant(report["origin"])
    require(
        len(times) == 48
        and origin <= instant(report["as_of"]) < times[0]
        and all(b - a >= HOUR for a, b in itertools.pairwise([origin] + times)),
        "invalid dates",
    )
    require(
        instant(report["created"]) >= instant(report["as_of"]), "invalid creation time"
    )
    paths = [report[key] for key in (("p10", "p50", "p90") if native else ("p50",))]
    require(
        all(len(path) == 48 for path in paths)
        and all(
            type(v) in (int, float) and math.isfinite(v) and v > 0
            for path in [*paths, [report["close"]]]
            for v in path
        )
        and all(list(row) == sorted(row) for row in zip(*paths)),
        "invalid paths",
    )
    return {**report, "receipt": pin}


def score(report, actuals, asof):
    require(asof <= datetime.now(UTC), "future outcome")
    data = vintages(actuals, report["symbol"], asof)
    times = list(map(instant, report["dates"]))
    require(all(t in data for t in times), "incomplete outcomes")
    y = [float(data[t][max(data[t])]) for t in times]

    def error(path):
        return sum(abs(x - v) for x, v in zip(path, y, strict=True)) / len(y)

    result = {
        "receipt": report["receipt"],
        "through": asof.isoformat(),
        "outcome_hash": fingerprint(y),
        "mae": error(report["p50"]),
        "last_value_mae": error([report["close"]] * len(y)),
        "created_before_first_target": instant(report["created"]) < times[0],
    }
    if "p10" in report:
        result["coverage_80"] = sum(
            l <= x <= u for l, x, u in zip(report["p10"], y, report["p90"], strict=True)
        ) / len(y)
    return result


class MarketReader:
    def __init__(self, path, pin):
        self.report = load(path, pin)

    def tools(self):
        return [
            {
                "name": "gnomon_market_forecast",
                "description": "Pinned dated forecast only. Historical unless independently checked. No orders.",
                "inputSchema": {
                    "type": "object",
                    "properties": {},
                    "additionalProperties": False,
                },
            }
        ]

    def call(self, name, args):
        if name != "gnomon_market_forecast" or args != {}:
            return {"status": "unscored"}
        r = self.report
        return {**r, "stale": datetime.now(UTC) >= instant(r["dates"][0])}


def run(args):
    try:
        if args.mode == "market-serve":
            from .mcp_server import serve

            return serve(session=MarketReader(args.path, args.pin))
        asof = instant(args.as_of)
        if args.mode == "market-score":
            print(json.dumps(score(load(args.path, args.pin), args.actuals, asof)))
            return 0
        bars, future = read_bars(args.path, args.symbol, asof, args.calendar)
        report = snapshot(args.symbol, asof, bars, future, args.checkpoint)
        from .series import save

        if save(args.out, json.dumps(report, allow_nan=False)):
            return 2
        print(json.dumps({"receipt": report["receipt"], "model": report["model"]}))
        return 0
    except (
        ImportError,
        ValueError,
        TypeError,
        KeyError,
        RuntimeError,
        ArithmeticError,
        csv.Error,
        OverflowError,
        IndexError,
    ):
        print(
            json.dumps(
                {
                    "status": "withheld",
                    "reason": "check market grid, availability, model dependencies or pin",
                }
            )
        )
        return 2
