import csv
import json
import sqlite3
import subprocess
from datetime import timedelta

import pytest

from gnomon import reader
from gnomon.cli import main
from gnomon.publisher import demo, refresh
from gnomon.reader import Reader


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "shop"
    demo(root)
    return root


def test_operator_and_refresh(project, capsys):
    assert main(["local", "refresh", str(project)]) == 1
    report = json.loads(capsys.readouterr().out)
    data = report["metrics"]["revenue"]
    assert data["comparison"] == {
        "current": 12320,
        "previous": 14000,
        "delta": -1680,
        "change_pct": -12,
    }
    assert data["contributions"] == {"North": -2100, "South": 420}
    assert data["forecast"]["weekly_total_mae"] == {
        "weekly_repeat": 420,
        "expanding_mean": 420,
    }
    assert data["forecast"]["next_7_days_total"] == 12320
    path = project / "public/latest.json"
    assert (
        path.read_bytes()
        == (project / "history" / (report["receipt"] + ".json")).read_bytes()
    )
    assert main(["local", "demo", str(project)]) == 2
    config = project / "business.toml"
    config.write_text(config.read_text().replace("true", "false").replace("10", "15"))
    assert main(["local", "refresh", str(project)]) == 0
    assert "North" not in path.read_text()
    assert len(list((project / "history").iterdir())) == 2
    config.write_text("invalid")
    assert main(["local", "refresh", str(project)]) == 2
    assert reader.read(path)["status"] == "withheld"


@pytest.mark.parametrize(
    "variant,reason",
    [
        ("gap", "incomplete_history"),
        ("duplicate", "duplicate_day"),
        ("unexpected", "unknown_segment"),
        ("future", "unclosed_period"),
        ("bad", "invalid_amount"),
        ("nan", "invalid_amount"),
        ("header", "invalid_columns"),
    ],
)
def test_deny(project, variant, reason):
    refresh(project)
    path = project / "stores.csv"
    lines = path.read_text().splitlines()
    if variant == "gap":
        lines.pop()
    elif variant == "duplicate":
        lines.append(lines[-1])
    elif variant == "header":
        lines[0] = "day,day,amount,segment"
    else:
        parts = lines[-1].split(",")
        if variant == "future":
            parts[0] = "2099-01-01"
        elif variant == "unexpected":
            parts[1] = "private"
        else:
            parts[2] = "NaN" if variant == "nan" else "secret"
        lines[-1] = ",".join(parts)
    path.write_text("\n".join(lines))
    refresh(project)
    result = Reader(project / "public/latest.json").call(
        "gnomon_investigate", {"metric": "revenue"}
    )
    assert result["status"] == "withheld" and result["reason"] == reason
    assert set(result) == {
        "status",
        "reason",
        "receipt",
        "published",
        "expires",
        "metric",
    }


def test_stale_or_modified(project, monkeypatch):
    refresh(project)
    path = project / "public/latest.json"
    original = path.read_text()
    path.write_text(original.replace("12320", "12000"))
    assert reader.read(path)["reason"] == "receipt_mismatch"
    path.write_text(original)
    future = reader.now() + timedelta(days=2)
    monkeypatch.setattr(reader, "now", lambda: future)
    assert reader.read(path)["reason"] == "refresh_required"


def test_sqlite(project):
    expected = refresh(project)["metrics"]
    db = project / "db.sqlite"
    connection = sqlite3.connect(db)
    with connection, (project / "stores.csv").open() as data:
        connection.execute("create table daily(day,segment,amount,private_note)")
        connection.executemany(
            "insert into daily values (?,?,?,?)", list(csv.reader(data))[1:]
        )
    connection.close()
    original = db.read_bytes()
    config = project / "business.toml"
    config.write_text(config.read_text().replace("stores.csv", "db.sqlite"))
    assert refresh(project)["metrics"] == expected
    assert db.read_bytes() == original


def test_check(project):
    refresh(project)
    session = Reader(project / "public/latest.json")
    for pct, verdict in [(-12, "verified"), (12, "incorrect")]:
        assert (
            session.call("gnomon_check_change", {"metric": "revenue", "percent": pct})[
                "verdict"
            ]
            == verdict
        )
    path = project / "stores.csv"
    lines = path.read_text().splitlines()
    for i in range(1, len(lines)):
        fields = lines[i].split(",")
        fields[2] = "0"
        lines[i] = ",".join(fields)
    path.write_text("\n".join(lines))
    refresh(project)
    assert (
        session.call("gnomon_check_change", {"metric": "revenue", "percent": 0})[
            "verdict"
        ]
        == "insufficient_evidence"
    )


def exercise(settings):
    requests = [("initialize", {}), ("tools/list", {})]
    for name, args in [
        ("metrics", {}),
        ("investigate", {"metric": "revenue"}),
        ("outlook", {"metric": "revenue"}),
        ("check_change", {"metric": "revenue", "percent": -12}),
        ("read", {"path": "../stores.csv"}),
        ("investigate", {"metric": "revenue", "path": "/etc/passwd"}),
        ("metrics", {"provider": "remote"}),
    ]:
        requests.append(("tools/call", {"name": "gnomon_" + name, "arguments": args}))
    lines = [
        json.dumps({"jsonrpc": "2.0", "id": i, "method": name, "params": params})
        for i, (name, params) in enumerate(requests)
    ]
    proc = subprocess.run(
        [settings["command"], *settings["args"]],
        input="\n".join(lines) + "\n",
        text=True,
        capture_output=True,
        timeout=20,
        check=True,
    )
    assert all(
        k not in proc.stdout + proc.stderr
        for k in ("INTERNAL_ONLY", "stores.csv", "private_note", "/etc/passwd")
    )
    results = [json.loads(line)["result"] for line in proc.stdout.splitlines()]
    assert len(results[1]["tools"]) == 4
    assert results[3]["structuredContent"]["comparison"]["delta"] == -1680
    assert results[4]["structuredContent"]["folds"] == 4
    assert results[5]["structuredContent"]["verdict"] == "verified"
    assert [r["isError"] for r in results[2:]] == [False] * 4 + [True] * 3


def test_stdio(project, capsys):
    refresh(project)
    assert main(["local", "config", str(project)]) == 0
    exercise(json.loads(capsys.readouterr().out)["mcpServers"]["gnomon-business"])


def test_independent_totals(project, capsys):
    config = project / "business.toml"
    config.write_text(config.read_text() + 'control = "close.csv"\n')
    close = project / "close.csv"
    with close.open("w") as file:
        file.write("day,segment,amount\n")
        for i in range(1, 57):
            day = reader.now().date() - timedelta(days=i)
            file.write(
                f"{day},total,{2000 + (i % 7 - 3) * 100 - (240 if i <= 7 else 0)}\n"
            )
    assert refresh(project)["metrics"]["revenue"]["daily_control"] == "matched"
    assert main(["local", "brief", str(project)]) == 0
    assert "-12.00%" in capsys.readouterr().out
    close.write_text(close.read_text().replace(",total,2000", ",total,2001", 1))
    assert (
        refresh(project)["metrics"]["revenue"]["reason"]
        == "daily_reconciliation_failed"
    )
