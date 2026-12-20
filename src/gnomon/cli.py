"""The publisher CLI and isolated summary reader share no provider settings."""

import argparse
import json
import os
import sys
from decimal import Decimal
from pathlib import Path

from . import __version__
from .reader import Reader, assurance, publication_only, read


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="gnomon",
        description="Private weekly briefings. Start with gnomon demo ~/shop",
    )
    parser.add_argument("--version", action="version", version=__version__)
    actions = parser.add_subparsers(required=True, dest="mode")
    forecast = actions.add_parser(
        "forecast", help="Backtest and forecast one regular CSV series"
    )
    score = actions.add_parser(
        "score", help="Score a saved series forecast against dated actuals"
    )
    for cmd in (forecast, score):
        cmd.add_argument("path", type=Path)
        cmd.add_argument(
            "--series", required=True, help="Series identifier, e.g. BTCUSD"
        )
        cmd.add_argument("--unit", required=True)
    forecast.add_argument("--time", default="time")
    forecast.add_argument("--target", default="value")
    forecast.add_argument(
        "--horizon", required=True, type=int, help="Number of observations ahead"
    )
    forecast.add_argument(
        "--season", type=int, default=0, help="Optional seasonal lag in observations"
    )
    forecast.add_argument("--folds", type=int, default=3)
    forecast.add_argument(
        "--external",
        type=Path,
        help="Optional dated point forecasts CSV for this origin",
    )
    forecast.add_argument(
        "--out", type=Path, help="New private JSON file for later scoring"
    )
    market = actions.add_parser(
        "market", help="As-of hourly forecast from dated market vintages"
    )
    market.add_argument("path", type=Path)
    market.add_argument("--as-of", required=True)
    market.add_argument("--symbol", required=True)
    market.add_argument("--calendar", type=Path)
    market.add_argument("--checkpoint", type=Path)
    market.add_argument("--out", type=Path, required=True)
    view = actions.add_parser(
        "market-serve", help="Serve one pinned market forecast over MCP"
    )
    view.add_argument("path", type=Path)
    view.add_argument("--pin", required=True)
    verify = actions.add_parser(
        "market-score", help="Score all 48 forecast closes at a dated cutoff"
    )
    verify.add_argument("path", type=Path)
    verify.add_argument("--actuals", type=Path, required=True)
    verify.add_argument("--as-of", required=True)
    verify.add_argument("--pin", required=True)
    score.add_argument("--pin", help="Previously recorded forecast receipt")
    score.add_argument("--actuals", type=Path, required=True)
    review_cmd = actions.add_parser(
        "review", help="Compare an archived forecast with the current matching week"
    )
    review_cmd.add_argument("path", type=Path, metavar="PROJECT")
    review_cmd.add_argument("receipt")
    config = actions.add_parser(
        "config", help="Print MCP host settings for this publication"
    )
    config.add_argument("path", type=Path, metavar="PROJECT")
    config.add_argument(
        "--docker", action="store_true", help="Use local image with network disabled"
    )
    preview = actions.add_parser("shadow", help="Review proposed interruptions locally")
    preview.add_argument("path", type=Path, metavar="PROJECT")
    preview.add_argument("--label", nargs=3, metavar=("RECEIPT", "METRIC", "OUTCOME"))
    for name, help_text in [
        ("demo", "Create a new synthetic retail project and refresh"),
        ("check", "Validate current extracts and contracts without publishing"),
        ("refresh", "Rebuild approved summaries from business.toml"),
        ("brief", "Read the local weekly briefing"),
        ("show", "Inspect the current published summaries"),
        ("serve", "Read-only MCP over stdio from latest.json"),
    ]:
        command = actions.add_parser(name, help=help_text)
        if name == "refresh":
            command.add_argument(
                "--shadow",
                action="store_true",
                help="Record private notification comparison",
            )
        command.add_argument(
            "path", type=Path, metavar="REPORT" if name == "serve" else "PROJECT"
        )

    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["local"]:  # Pilot scripts
        argv = argv[1:]
    args = parser.parse_args(argv)

    try:
        if args.mode in ("market", "market-serve", "market-score"):
            from .market import run

            return run(args)
        if args.mode in ("forecast", "score"):
            from .series import run

            return run(args)
        root = args.path.absolute()
        if args.mode == "config":
            return print_config(root, args.docker)
        if args.mode == "serve":
            from .mcp_server import serve

            return serve(session=Reader(root))
        from .publisher import demo, refresh

        if args.mode == "shadow":
            from .shadow import review_shadow

            result = review_shadow(root, args.label)
            print(json.dumps(result, indent=2))
            return 0 if result["status"] == "current" else 2
        if args.mode == "check":
            from .publisher import preflight

            result = preflight(root)
            print(json.dumps(result, indent=2))
            return 0 if result["status"] == "checked" else 2
        if args.mode == "review":
            from .publisher import review

            result = review(root, args.receipt)
            print(json.dumps(result, indent=2))
            return 0 if result["status"] == "scored" else 2
        if args.mode == "demo":
            demo(root)
        report = (
            read(root / "public/latest.json")
            if args.mode in ("show", "brief")
            else refresh(root, shadow=args.mode == "refresh" and args.shadow)
        )
    except FileExistsError:
        report = {"status": "withheld", "reason": "output_exists"}
    except OSError:
        report = {"status": "withheld", "reason": "check_local_permissions"}
    if args.mode == "refresh" and report["status"] != "published":
        print(
            "Disconnect the reader until a successful refresh. Prior results may still be accessible.",
            file=sys.stderr,
        )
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
                f"{os.getuid() or 65534}:{os.getgid() if os.getuid() else 0}",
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
        if pct is None:
            change = "percentage undefined"
        elif Decimal(pct) == 0 and Decimal(c["delta"]) != 0:
            change = (
                "up less than 0.0001%"
                if Decimal(c["delta"]) > 0
                else "down less than 0.0001%"
            )
        else:
            digits = 2 if round(Decimal(pct), 2) == Decimal(pct) else 4
            change = f"{Decimal(pct):+.{digits}f}%"
        print(
            f"\n{name}   {data['current_start']} – {data['through']}   {'REVIEW' if data['attention'] else 'OK'}"
        )
        print(
            f"  {data['unit']} {Decimal(c['current']):,}   ({change} vs {Decimal(c['previous']):,} in the previous seven days)"
        )
        for key, delta in sorted(
            data["contributions"].items(), key=lambda pair: -abs(Decimal(pair[1]))
        ):
            days = data["segment_days"][key]
            print(
                f"  {key}   {Decimal(delta):+,}   lower on {days['days_lower']} days, higher on {days['days_higher']} days"
            )
        if data["warnings"]:
            labels = {
                "inactive_segment": "check zero activity against source records",
                "segment_change": "segment threshold reached",
                "total_change": "review the overall change or comparison base",
            }
            for warning in data["warnings"]:
                print("  •", labels[warning])
        f = data["forecast"]
        if f:
            print(
                f"  Next seven days   {Decimal(f['next_7_days_total']):,}   via {f['model']}"
            )
            print(
                f"  Four selection weeks   mean absolute error {Decimal(f['weekly_total_mae'][f['model']]):,}"
            )
            if f["sparse_history"]:
                print("  Sparse history. Use caution.")
        else:
            print(
                "  Outlook withheld. Confirm inactive segments or provide 56 complete days."
            )
        print(" ", assurance(data))
    print("\nReceipt", report["receipt"])
