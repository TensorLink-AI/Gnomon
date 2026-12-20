"""Local producer. Only public/latest.json needs to be mounted for the reader."""

import csv
import json
import os
import re
import sqlite3
import tempfile
import tomllib
from datetime import timedelta
from decimal import Decimal

from .analysis import NAME, Hold, analyse
from .reader import FORMAT, fingerprint, now, publication_only, valid_metric


def demo(root):
    root.mkdir(mode=0o700, parents=True, exist_ok=False)
    (root / "business.toml").write_text(
        """[revenue]
source = "stores.csv"
unit = "AUD"
segments = ["North", "South"]
publish_segments = true
alert_pct = 10
""",
        encoding="utf-8",
    )
    today = now().date()
    with (root / "stores.csv").open("x", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(["day", "segment", "amount", "private_note"])
        for i in range(56, 0, -1):
            for segment in ("North", "South"):
                amount = 1000 + (i % 7 - 3) * 50
                if i <= 7:
                    amount -= 300 if segment == "North" else -60
                writer.writerow(
                    [today - timedelta(days=i), segment, amount, "INTERNAL_ONLY"]
                )


def replace_file(path, content, *, publish=False):
    folder = path.parent.parent if publish else path.parent
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=folder, delete=False) as file:
            temporary = file.name
            if publish and hasattr(os, "getuid") and os.getuid() == 0:
                os.fchmod(file.fileno(), 0o640)
            file.write(content)
            file.flush()
            os.fsync(file.fileno())
        os.replace(file.name, path)
        if os.name == "posix":
            fd = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
    finally:
        if temporary and os.path.exists(temporary):
            os.unlink(temporary)


def refresh(root, *, shadow=False):
    # Serialize, including withdrawal. A waiting job reads the current config
    # only after its predecessor has finished publishing.
    if (root / ".refresh.lock").is_symlink():
        raise OSError("unsafe lock")
    with (root / ".refresh.lock").open("a+b") as handle:
        if os.name == "posix":
            import fcntl

            fcntl.flock(handle, fcntl.LOCK_EX)
        else:
            import msvcrt

            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        signals = {} if shadow else None
        report = _refresh(root, signals)
        if shadow and report["status"] == "published":
            from .shadow import record

            record(root, report, signals)
        return report


def _refresh(root, signals):
    folder = root / "public"
    folder.mkdir(mode=0o700, exist_ok=True)
    if folder.is_symlink():
        return {"status": "withheld", "reason": "disconnect_reader"}
    if hasattr(os, "getuid") and os.getuid() == 0:
        if folder.stat().st_gid != 0:
            raise OSError("unsafe publication group")
        folder.chmod(0o750)
    path = folder / "latest.json"
    pending = b'{"status":"withheld","reason":"refresh_required","format":"pending"}'
    # Replace the directory entry itself. Never follow a symlink to the target.
    safe = publication_only(folder)
    replace_file(path, pending, publish=True)
    archive = root / "history"
    if not safe or archive.is_symlink() or (root / ".units.json").is_symlink():
        return {"status": "withheld", "reason": "unsafe_publication_directory"}
    stamp = now()
    try:
        metrics, units = evaluate(root, stamp, signals)
    except ValueError as exc:
        return {"status": "withheld", "reason": str(exc)}
    units_path = root / ".units.json"
    replace_file(units_path, json.dumps(units).encode())
    archive.mkdir(mode=0o700, exist_ok=True)
    issued = now()
    if issued.date() != stamp.date():
        return {"status": "withheld", "reason": "refresh_required"}
    payload = {
        "format": FORMAT,
        "status": "published",
        "published": issued.isoformat(),
        "expires": (stamp + timedelta(days=1))
        .replace(hour=0, minute=0, second=0, microsecond=0)
        .isoformat(),
        "metrics": metrics,
    }
    payload["receipt"] = fingerprint(payload)
    content = json.dumps(payload, allow_nan=False, sort_keys=True).encode()
    with (archive / (payload["receipt"] + ".json")).open("xb") as file:
        file.write(content)
        file.flush()
        os.fsync(file.fileno())
    if now().date() != stamp.date() or not publication_only(folder):
        return {"status": "withheld", "reason": "refresh_required"}
    replace_file(path, content, publish=True)
    if now().date() != stamp.date():
        replace_file(path, pending, publish=True)
        return {"status": "withheld", "reason": "refresh_required"}
    return payload


def review(root, receipt):
    """Compare two archived publications without granting the reader history access."""
    from datetime import date, datetime

    from .reader import amount_json, read

    if not re.fullmatch("[a-f0-9]{64}", receipt) or (root / "history").is_symlink():
        return {"status": "withheld", "reason": "invalid_receipt"}
    try:
        path = root / "history" / (receipt + ".json")
        if path.is_symlink():
            raise ValueError
        original = json.loads(path.read_bytes())
        if (
            original.pop("receipt") != receipt
            or fingerprint(original) != receipt
            or original["format"] != FORMAT
        ):
            raise ValueError
        latest = read(root / "public/latest.json")
        if latest["status"] != "published":
            return latest
        scores = {}
        for key, prior in original["metrics"].items():
            actual = latest["metrics"].get(key, {})
            if (
                prior["status"] != "ready"
                or not prior["forecast"]
                or actual.get("status") != "ready"
                or prior["unit"] != actual["unit"]
            ):
                continue
            if date.fromisoformat(prior["through"]) + timedelta(
                days=7
            ) != date.fromisoformat(actual["through"]):
                continue
            if datetime.fromisoformat(
                original["published"]
            ).date() != date.fromisoformat(actual["current_start"]):
                continue
            f = prior["forecast"]
            value = actual["comparison"]["current"]
            scores[key] = {
                "unit": prior["unit"],
                "observed": value,
                "control": actual["daily_control"],
                "selected": f["model"],
                "predictions": f["candidates"],
                "absolute_error": {
                    k: amount_json(abs(Decimal(v) - Decimal(value)))
                    for k, v in f["candidates"].items()
                },
            }
        if scores:
            return {
                "status": "scored",
                "forecast_receipt": receipt,
                "actual_receipt": latest["receipt"],
                "issued": original["published"],
                "scores": scores,
                "scope": "Issued during first target day. Check for later revisions and unchanged business definitions.",
            }
        return {"status": "withheld", "reason": "no_matching_target_week"}
    except (OSError, KeyError, ValueError, TypeError):
        return {"status": "withheld", "reason": "invalid_receipt"}


def evaluate(root, stamp, signals=None):
    try:
        config = tomllib.loads((root / "business.toml").read_text(encoding="utf-8"))
        units_path = root / ".units.json"
        units = json.loads(units_path.read_bytes()) if units_path.exists() else {}
        if (
            not isinstance(units, dict)
            or not config
            or not all(
                NAME.fullmatch(k) and isinstance(v, dict) for k, v in config.items()
            )
        ):
            raise ValueError
    except (OSError, ValueError):
        raise ValueError("invalid_configuration") from None
    metrics = {}
    end = stamp.date() - timedelta(days=1)
    for key, spec in config.items():
        try:
            if key in units and units[key] != spec.get("unit"):
                raise Hold("unit_mismatch")
            drivers = None if signals is None else signals.setdefault(key, {})
            metrics[key] = analyse(root, spec, end, drivers)
            units[key] = spec["unit"]
        except Hold as exc:
            metrics[key] = {"status": "withheld", "reason": str(exc), "attention": True}
        except (OSError, sqlite3.Error, csv.Error, ValueError, TypeError, RuntimeError):
            metrics[key] = {
                "status": "withheld",
                "reason": "source_unavailable",
                "attention": True,
            }
    if not all(valid_metric(m, end) for m in metrics.values()):
        raise ValueError("invalid_publication")
    return metrics, units


def preflight(root):
    if (
        (root / ".units.json").is_symlink()
        or (root / "history").is_symlink()
        or ((root / "public").exists() and not publication_only(root / "public"))
    ):
        return {"status": "withheld", "reason": "unsafe_publication_directory"}
    try:
        metrics, _ = evaluate(root, now())
    except ValueError as exc:
        return {"status": "withheld", "reason": str(exc)}
    return {
        "status": "checked"
        if all(m["status"] == "ready" for m in metrics.values())
        else "withheld",
        "metrics": {
            k: {
                "status": v["status"],
                "reason": v.get("reason"),
                "forecast_ready": bool(v.get("forecast")),
            }
            for k, v in metrics.items()
        },
    }
