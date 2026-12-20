"""The assistant has no query language, source handles or execution session."""

import hashlib
import json
import math
from datetime import UTC, datetime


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
        if value["format"] != "gnomon-weekly-1" or not (
            datetime.fromisoformat(value["published"])
            <= now()
            < datetime.fromisoformat(value["expires"])
        ):
            return {"status": "withheld", "reason": "refresh_required"}
        receipt = value.pop("receipt")
        if receipt != fingerprint(value):
            return {"status": "withheld", "reason": "receipt_mismatch"}
        return {**value, "receipt": receipt}
    except (OSError, ValueError, TypeError, KeyError):
        return {"status": "withheld", "reason": "publication_unavailable"}


class Reader:
    def __init__(self, path):
        self.path = path

    def tools(self):
        metric = {
            "metric": {
                "type": "string",
                "description": "Exact alias from gnomon_metrics",
            }
        }

        def tool(name, description, properties):
            return {
                "name": name,
                "description": description,
                "annotations": {"readOnlyHint": True, "openWorldHint": False},
                "inputSchema": {
                    "type": "object",
                    "properties": properties,
                    "required": list(properties),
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
                        "type": "number",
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
        if not schema or type(args) != dict or set(args) != set(schema["required"]):
            return invalid()
        report = read(self.path)
        if report["status"] != "published":
            return report
        base = {k: report[k] for k in ("receipt", "published", "expires")}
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
        data = metrics[key]
        base.update(metric=key, status=data["status"])
        if data["status"] != "ready":
            return {**base, "reason": data["reason"]}
        base.update(
            unit=data["unit"],
            through=data["through"],
            daily_control=data["daily_control"],
        )
        if name == "gnomon_outlook":
            return {**base, **data["forecast"]}
        if name == "gnomon_check_change":
            pct = args["percent"]
            if (
                type(pct) not in (float, int)
                or abs(pct) > 1e20
                or not math.isfinite(pct)
            ):
                return invalid()
            actual = data["comparison"]["change_pct"]
            verdict = (
                "insufficient_evidence"
                if actual is None
                else "verified"
                if abs(actual - pct) <= 0.010000001
                else "incorrect"
            )
            return {
                **base,
                "verdict": verdict,
                "actual_pct": actual,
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
                    "attention",
                    "alert_pct",
                )
            },
            "limitation": "Reported totals only. Check source completeness, revisions and business events before attributing cause.",
        }
