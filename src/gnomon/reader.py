"""The assistant has no query language, source handles or execution session."""

import hashlib
import json
import re
from datetime import UTC, datetime, timedelta
from decimal import Decimal, localcontext
from fractions import Fraction

NAME = re.compile(r"[a-zA-Z][a-zA-Z0-9_-]{0,47}")
FORMAT = "gnomon-weekly-2"
LIMIT = "Four selection folds on today's snapshot. No vintage history or calibrated intervals."
REASONS = {
    "invalid_columns",
    "invalid_row",
    "unsupported_source",
    "invalid_date",
    "unclosed_period",
    "unknown_segment",
    "duplicate_day",
    "invalid_amount",
    "incomplete_history",
    "invalid_contract",
    "control_reuses_source",
    "daily_reconciliation_failed",
    "source_unavailable",
    "control_required",
    "unit_mismatch",
    "insufficient_activity",
    "small_group",
    "segment_reconciliation_failed",
}


def amount_json(number):
    # Never round a monetary amount through binary floating point.
    return int(number) if number == int(number) else format(number, "f")


def percentage(previous, current):
    if previous <= 0:
        return None
    with localcontext() as ctx:
        ctx.prec = 60
        return amount_json(round(100 * (current - previous) / previous, 4))


def valid_amount(value):
    return type(value) in (int, str) and bool(
        re.fullmatch(r"-?[0-9]{1,22}(?:[.][0-9]{1,4})?", str(value))
    )


def valid_metric(item, through):
    if item["status"] == "withheld":
        return (
            set(item) == {"status", "reason", "attention"}
            and item["reason"] in REASONS
            and item["attention"] is True
        )
    if set(item) != {
        "status",
        "unit",
        "through",
        "previous_start",
        "current_start",
        "comparison",
        "segment_control",
        "daily_control",
        "alert_pct",
        "attention",
        "warnings",
        "contributions",
        "segment_days",
        "forecast",
    }:
        return False
    if (
        item["status"] != "ready"
        or not NAME.fullmatch(item["unit"])
        or item["through"] != through.isoformat()
        or item["previous_start"] != (through - timedelta(days=13)).isoformat()
        or item["current_start"] != (through - timedelta(days=6)).isoformat()
        or item["segment_control"] not in ("matched", "absent")
        or item["daily_control"] not in ("matched", "absent")
        or type(item["alert_pct"]) not in (int, float)
        or not 0 < item["alert_pct"] <= 10000
        or type(item["warnings"]) != list
        or not set(item["warnings"])
        <= {"total_change", "inactive_segment", "segment_change"}
        or item["attention"] is not bool(item["warnings"])
    ):
        return False
    c = item["comparison"]
    if set(c) != {"previous", "current", "delta", "change_pct"} or not all(
        valid_amount(c[k]) for k in ("previous", "current", "delta")
    ):
        return False
    prev, current = Decimal(c["previous"]), Decimal(c["current"])
    if (
        current - prev != Decimal(c["delta"])
        or (c["change_pct"] is not None and not valid_amount(c["change_pct"]))
        or percentage(prev, current) != c["change_pct"]
    ):
        return False
    parts = item["contributions"]
    if (
        type(parts) != dict
        or type(item["segment_days"]) != dict
        or set(parts) != set(item["segment_days"])
        or len(parts) > 100
    ):
        return False
    for key, amount in parts.items():
        info = item["segment_days"][key]
        if (
            not NAME.fullmatch(key)
            or not valid_amount(amount)
            or set(info) != {"days_lower", "days_higher"}
            or not all(type(x) == int and x >= 0 for x in info.values())
            or sum(info.values()) > 7
        ):
            return False
    if parts and sum(map(Decimal, parts.values())) != current - prev:
        return False
    f = item["forecast"]
    if f is None:
        return True
    models = {"weekly_repeat", "expanding_mean"}
    return (
        set(f)
        == {
            "model",
            "next_7_days_total",
            "candidates",
            "weekly_total_mae",
            "sparse_history",
            "folds",
            "limitation",
        }
        and f["model"] in models
        and f["folds"] == 4
        and f["limitation"] == LIMIT
        and type(f["sparse_history"]) == bool
        and all(
            type(f[k]) == dict
            and set(f[k]) == models
            and all(map(valid_amount, f[k].values()))
            for k in ("candidates", "weekly_total_mae")
        )
        and valid_amount(f["next_7_days_total"])
        and f["next_7_days_total"] == f["candidates"][f["model"]]
    )


def assurance(data):
    if data["segment_control"] == "matched":
        return "Segment values reconciled against the supplied control. Check its independence."
    if data["daily_control"] == "matched":
        return "Daily totals reconciled. Segment allocations remain unchecked."
    return "Completeness unknown. No independent daily control."


def now():
    return datetime.now(UTC)


def fingerprint(payload):
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def publication_only(folder):
    # Docker mounts the whole directory to follow atomic replacements.
    return not folder.is_symlink() and all(
        item.name == "latest.json" and not item.is_symlink() and item.is_file()
        for item in folder.iterdir()
    )


def read(path):
    try:
        if path.is_symlink() or not publication_only(path.parent):
            return {"status": "withheld", "reason": "unsafe_publication_directory"}
        value = json.loads(path.read_bytes())
        if value.get("format") != FORMAT:
            return {"status": "withheld", "reason": "refresh_required"}
        stamp = datetime.fromisoformat(value["published"])
        if (
            stamp.tzinfo != UTC
            or stamp.isoformat() != value["published"]
            or value["expires"]
            != (stamp + timedelta(days=1))
            .replace(hour=0, minute=0, second=0, microsecond=0)
            .isoformat()
            or not stamp <= now() < datetime.fromisoformat(value["expires"])
        ):
            return {"status": "withheld", "reason": "refresh_required"}
        receipt = value.pop("receipt")
        if receipt != fingerprint(value):
            return {"status": "withheld", "reason": "receipt_mismatch"}
        if (
            set(value) != {"format", "published", "expires", "metrics", "status"}
            or value["status"] != "published"
            or not value["metrics"]
            or not all(
                NAME.fullmatch(name)
                and valid_metric(item, stamp.date() - timedelta(days=1))
                for name, item in value["metrics"].items()
            )
        ):
            return {"status": "withheld", "reason": "invalid_publication"}
        return {**value, "receipt": receipt}
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        OverflowError,
        RecursionError,
    ):
        return {"status": "withheld", "reason": "publication_unavailable"}


class Reader:
    def __init__(self, path):
        self.path = path
        self.investigated = {}

    def tools(self):
        metric = {
            "metric": {
                "type": "string",
                "description": "Exact alias from gnomon_metrics",
            }
        }

        def tool(name, description, properties):
            required = list(properties)
            if properties:
                properties = {
                    **properties,
                    "expected_receipt": {
                        "type": "string",
                        "pattern": "^[a-f0-9]{64}$",
                        "description": "Pass the receipt from gnomon_metrics. On revision_conflict restart all reads.",
                    },
                }
                description += " Pin expected_receipt on follow-ups."
            return {
                "name": name,
                "description": description,
                "annotations": {"readOnlyHint": True, "openWorldHint": False},
                "inputSchema": {
                    "type": "object",
                    "properties": properties,
                    "required": required,
                    "additionalProperties": False,
                },
            }

        return [
            tool(
                "gnomon_metrics",
                "List approved weekly metrics and attention flags. Withheld means stop and request a refresh.",
                {},
            ),
            tool(
                "gnomon_investigate",
                "Compare adjacent seven-day totals and approved segment contributions. Accounting differences cannot establish cause.",
                metric,
            ),
            tool(
                "gnomon_outlook",
                "Estimate the next seven-day total with local baselines and historical validation error.",
                metric,
            ),
            tool(
                "gnomon_check_change",
                "Check a signed week-over-week percentage to 0.01 percentage point. Checks arithmetic only.",
                {
                    **metric,
                    "percent": {
                        "type": ["number", "string"],
                        "description": "Signed percent, e.g. -12 for down 12%",
                    },
                },
            ),
        ]

    def call(self, name, args):
        def invalid():
            return {
                "status": "unscored",
                "error": {
                    "code": "INVALID_REQUEST",
                    "message": "Use listed tools, approved metric aliases and exact argument types.",
                },
            }

        schema = next(
            (t["inputSchema"] for t in self.tools() if t["name"] == name), None
        )
        if (
            not schema
            or type(args) != dict
            or not set(schema["required"]) <= set(args) <= set(schema["properties"])
        ):
            return invalid()
        report = read(self.path)
        if report["status"] != "published":
            return report
        base = {k: report[k] for k in ("receipt", "published", "expires")}
        pinned = args.get("expected_receipt")
        if name == "gnomon_metrics":
            self.investigated.clear()
        elif not isinstance(args["metric"], str):
            return invalid()
        elif (
            name in ("gnomon_check_change", "gnomon_outlook")
            and "expected_receipt" not in args
        ):
            pinned = self.investigated.get(args["metric"])
        if ("expected_receipt" in args or pinned is not None) and pinned != report[
            "receipt"
        ]:
            return {
                "status": "withheld",
                "reason": "revision_conflict",
                "retry": "Restart with gnomon_metrics and repeat all reads.",
            }
        metrics = report["metrics"]
        if name == "gnomon_metrics":
            return {
                **base,
                "status": "ok",
                "metrics": {
                    k: {
                        f: v[f]
                        for f in ("status", "unit", "attention", "reason", "through")
                        if f in v
                    }
                    for k, v in metrics.items()
                },
            }
        key = args["metric"]
        if type(key) != str or key not in metrics:
            return invalid()
        if name == "gnomon_investigate":
            self.investigated[key] = report["receipt"]
        data = metrics[key]
        base.update(metric=key, status=data["status"])
        if data["status"] != "ready":
            return {**base, "reason": data["reason"]}
        base.update(
            unit=data["unit"],
            through=data["through"],
            daily_control=data["daily_control"],
            segment_control=data["segment_control"],
        )
        base.update(warnings=data["warnings"], source_assurance=assurance(data))
        unconfirmed = (
            "inactive_segment" in data["warnings"]
            and data["segment_control"] == "absent"
        )
        if name == "gnomon_outlook":
            if unconfirmed:
                return {
                    **base,
                    "status": "withheld",
                    "reason": "confirm_inactive_segment",
                }
            if data["forecast"] is None:
                return {**base, "status": "withheld", "reason": "need_56_complete_days"}
            return {**base, **data["forecast"]}
        if name == "gnomon_check_change":
            pct = args["percent"]
            if type(pct) not in (int, float, Decimal, str) or not re.fullmatch(
                r"[+-]?[0-9]{1,24}(?:[.][0-9]{1,24})?", str(pct)
            ):
                return invalid()
            c = data["comparison"]
            prev, delta = (
                Fraction(c["previous"]),
                Fraction(c["current"]) - Fraction(c["previous"]),
            )
            claim = Fraction(str(pct))
            if prev <= 0:
                verdict = "insufficient_evidence"
            elif not ((claim == 0 and delta == 0) or claim * delta > 0) or abs(
                100 * delta / prev - claim
            ) > Fraction(1, 100):
                verdict = "incorrect"
            elif unconfirmed:
                verdict = "insufficient_evidence"
            else:
                verdict = "verified"
            return {
                **base,
                "verdict": verdict,
                "actual_pct": c["change_pct"],
                "direction": "up" if delta > 0 else "down" if delta < 0 else "flat",
                "scope": "Signed change in published totals only",
            }
        return {
            **base,
            **{
                k: data[k]
                for k in (
                    "previous_start",
                    "current_start",
                    "comparison",
                    "contributions",
                    "segment_days",
                    "attention",
                    "alert_pct",
                )
            },
            "direction": "up"
            if Decimal(data["comparison"]["delta"]) > 0
            else "down"
            if Decimal(data["comparison"]["delta"]) < 0
            else "flat",
            "breakdown": "published" if data["contributions"] else "private",
            "limitation": "Reported totals only. Check source completeness, revisions and business events before attributing cause.",
        }
