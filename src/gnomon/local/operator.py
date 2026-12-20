"""Local producer. Only public/latest.json needs to be mounted for the reader."""

import csv
import json
import os
import sqlite3
import sys
import tempfile
import tomllib
from datetime import timedelta
from pathlib import Path

from .analysis import analyse, Hold, NAME
from .reader import now, read, Reader, fingerprint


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
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as file:
        file.write(content)
        file.flush()
        os.fsync(file.fileno())
    os.replace(file.name, path)


def refresh(root):
    folder = root / "public"
    folder.mkdir(mode=0o700, exist_ok=True)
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
            metrics[key] = dict(status="withheld", reason=str(exc), attention=True)
        except (OSError, sqlite3.Error, csv.Error, ValueError, TypeError):
            metrics[key] = dict(
                status="withheld", reason="source_unavailable", attention=True
            )
    payload = dict(
        format="gnomon-weekly-1",
        status="published",
        published=stamp.isoformat(),
        expires=(stamp + timedelta(days=1))
        .replace(hour=0, minute=0, second=0, microsecond=0)
        .isoformat(),
        metrics=metrics,
    )
    payload["receipt"] = fingerprint(payload)
    content = json.dumps(payload, allow_nan=False, sort_keys=True).encode()
    archive = root / "history"
    archive.mkdir(mode=0o700, exist_ok=True)
    with (archive / (payload["receipt"] + ".json")).open("xb") as file:
        file.write(content)
    write_latest(path, content)
    return payload


def configure(commands):
    local = commands.add_parser(
        "local", help="Publish private business metrics and serve summary-only MCP"
    )
    actions = local.add_subparsers(required=True, dest="mode")
    config = actions.add_parser(
        "config", help="Print MCP host settings for this publication"
    )
    config.add_argument("path", type=Path, metavar="PROJECT")
    config.add_argument(
        "--docker", action="store_true", help="Use local image with network disabled"
    )
    for name, help_text in [
        ("demo", "Create a new synthetic retail project and refresh"),
        ("refresh", "Rebuild approved summaries from business.toml"),
        ("brief", "Read the local weekly briefing"),
        ("show", "Inspect the current published summaries"),
        ("serve", "Read-only MCP over stdio from latest.json"),
    ]:
        actions.add_parser(name, help=help_text).add_argument(
            "path", type=Path, metavar="REPORT" if name == "serve" else "PROJECT"
        )


def run(args):
    try:
        root = args.path.resolve()
        if args.mode == "config":
            folder = root / "public"
            if not (folder / "latest.json").is_file():
                print("Run local refresh first.", file=sys.stderr)
                return 2
            if args.docker:
                if "," in str(folder) or not hasattr(os, "getuid"):
                    print("Use a Unix host and a path without commas.", file=sys.stderr)
                    return 2
                settings = dict(
                    command="docker",
                    args=[
                        "run",
                        "--pull=never",
                        "--rm",
                        "-i",
                        "--network=none",
                        "--read-only",
                        "--cap-drop=ALL",
                        "--security-opt=no-new-privileges",
                        "--user",
                        f"{os.getuid()}:{os.getgid()}",
                        "--mount",
                        f"type=bind,src={folder},dst=/reports,readonly",
                        "gnomon-local:pilot",
                    ],
                )
            else:
                settings = dict(
                    command=sys.executable,
                    args=[
                        "-IB",
                        "-m",
                        "gnomon",
                        "local",
                        "serve",
                        str(folder / "latest.json"),
                    ],
                )
            print(json.dumps({"mcpServers": {"gnomon-business": settings}}, indent=2))
            return 0
        if args.mode == "serve":
            from ..mcp_server import serve

            return serve(session=Reader(root))
        if args.mode == "demo":
            demo(root)
        report = (
            read(root / "public/latest.json")
            if args.mode in ("show", "brief")
            else refresh(root)
        )
    except FileExistsError:
        report = dict(status="withheld", reason="output_exists")
    except OSError:
        report = dict(status="withheld", reason="check_local_permissions")
    if args.mode == "brief" and report["status"] == "published":
        print("GNOMON   /   Weekly briefing     •     Expires", report["expires"])
        for name, data in report["metrics"].items():
            if data["status"] != "ready":
                print(f"\n{name} withheld — {data['reason']}")
                continue
            c = data["comparison"]
            pct = c["change_pct"]
            change = f"{pct:+.2f}%" if pct is not None else "percentage undefined"
            print(
                f"\n{name}   {data['current_start']} – {data['through']}   {'REVIEW' if data['attention'] else 'OK'}"
            )
            print(
                f"  {data['unit']} {c['current']:,}   ({change} vs {c['previous']:,} in the previous seven days)"
            )
            for key, delta in sorted(
                data["contributions"].items(), key=lambda pair: -abs(pair[1])
            ):
                print(f"  {key}   {delta:+,}")
            f = data["forecast"]
            print(f"  Next seven days   {f['next_7_days_total']:,}   via {f['model']}")
            print(
                f"  Four historical weeks   mean absolute error {f['weekly_total_mae'][f['model']]:,}"
            )
            print(
                f"  Daily control totals {data['daily_control']}. Changes alone cannot establish cause."
            )
        print("\nReceipt", report["receipt"])
    else:
        print(json.dumps(report, indent=2))
    if report["status"] != "published" or any(
        v["status"] != "ready" for v in report["metrics"].values()
    ):
        return 2
    if args.mode == "refresh" and any(
        v["attention"] for v in report["metrics"].values()
    ):
        return 1
    return 0
