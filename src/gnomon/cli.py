"""The publisher CLI and isolated summary reader share no provider settings."""

import argparse
import json
import os
import sys
from pathlib import Path

from . import __version__
from .reader import Reader, publication_only, read


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="gnomon",
        description="Private weekly briefings. Start with gnomon demo ~/shop",
    )
    parser.add_argument("--version", action="version", version=__version__)
    actions = parser.add_subparsers(required=True, dest="mode")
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

    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["local"]:  # Pilot scripts
        argv = argv[1:]
    args = parser.parse_args(argv)

    try:
        root = args.path.absolute()
        if args.mode == "config":
            return print_config(root, args.docker)
        if args.mode == "serve":
            from .mcp_server import serve

            return serve(session=Reader(root))
        from .publisher import demo, refresh

        if args.mode == "demo":
            demo(root)
        report = (
            read(root / "public/latest.json")
            if args.mode in ("show", "brief")
            else refresh(root)
        )
    except FileExistsError:
        report = {"status": "withheld", "reason": "output_exists"}
    except OSError:
        report = {"status": "withheld", "reason": "check_local_permissions"}
    if args.mode == "brief" and report["status"] == "published":
        print_brief(report)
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


def print_config(root, docker):
    folder = root / "public"
    if not (folder / "latest.json").is_file() or not publication_only(folder):
        print(
            "Check the public directory and run gnomon refresh first.", file=sys.stderr
        )
        return 2
    if docker:
        if "," in str(folder) or not hasattr(os, "getuid"):
            print("Use a Unix host and a path without commas.", file=sys.stderr)
            return 2
        settings = {
            "command": "docker",
            "args": [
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
                "gnomon-reader:2",
            ],
        }
    else:
        settings = {
            "command": sys.executable,
            "args": [
                "-IB",
                "-m",
                "gnomon",
                "serve",
                str(folder / "latest.json"),
            ],
        }
    print(json.dumps({"mcpServers": {"gnomon-business": settings}}, indent=2))
    return 0


def print_brief(report):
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
