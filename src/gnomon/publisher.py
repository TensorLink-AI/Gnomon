"""Local producer. Only public/latest.json needs to be mounted for the reader."""

import csv
import json
import os
import sqlite3
import tempfile
import tomllib
from datetime import timedelta

from .analysis import NAME, Hold, analyse
from .reader import fingerprint, now, publication_only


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


def write_latest(path, content):
    with tempfile.NamedTemporaryFile(dir=path.parent.parent, delete=False) as file:
        file.write(content)
        file.flush()
        os.fsync(file.fileno())
    try:
        os.replace(file.name, path)
    finally:
        if os.path.exists(file.name):
            os.unlink(file.name)


def refresh(root):
    folder = root / "public"
    folder.mkdir(mode=0o700, exist_ok=True)
    if not publication_only(folder) or (root / "history").is_symlink():
        return {"status": "withheld", "reason": "unsafe_publication_directory"}
    path = folder / "latest.json"
    # Withdraw the previous publication before reading any changed permissions.
    write_latest(
        path, b'{"status":"withheld","reason":"refresh_required","format":"pending"}'
    )
    stamp = now()
    try:
        config = tomllib.loads((root / "business.toml").read_text(encoding="utf-8"))
        if not config or not all(
            NAME.fullmatch(k) and isinstance(v, dict) for k, v in config.items()
        ):
            raise ValueError
    except (OSError, ValueError):
        return {"status": "withheld", "reason": "invalid_configuration"}
    metrics = {}
    for key, spec in config.items():
        try:
            metrics[key] = analyse(root, spec, stamp.date() - timedelta(days=1))
        except Hold as exc:
            metrics[key] = {"status": "withheld", "reason": str(exc), "attention": True}
        except (OSError, sqlite3.Error, csv.Error, ValueError, TypeError):
            metrics[key] = {
                "status": "withheld",
                "reason": "source_unavailable",
                "attention": True,
            }
    payload = {
        "format": "gnomon-weekly-1",
        "status": "published",
        "published": stamp.isoformat(),
        "expires": (stamp + timedelta(days=1))
        .replace(hour=0, minute=0, second=0, microsecond=0)
        .isoformat(),
        "metrics": metrics,
    }
    payload["receipt"] = fingerprint(payload)
    content = json.dumps(payload, allow_nan=False, sort_keys=True).encode()
    archive = root / "history"
    archive.mkdir(mode=0o700, exist_ok=True)
    with (archive / (payload["receipt"] + ".json")).open("xb") as file:
        file.write(content)
    write_latest(path, content)
    return payload
