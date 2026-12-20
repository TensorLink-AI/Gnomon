"""Regressions for the independent review of b8a22d29."""

import csv
import json
import os
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal

import pytest

from gnomon import publisher, reader
from gnomon.analysis import compare
from gnomon.cli import main
from gnomon.publisher import demo, refresh, review
from gnomon.reader import Reader, fingerprint


@pytest.fixture
def shop(tmp_path):
    root = tmp_path / "shop"
    demo(root)
    return root


def change(root, edit):
    source = root / "stores.csv"
    rows = list(csv.reader(source.read_text().splitlines()))
    edit(rows)
    with source.open("w", newline="") as file:
        csv.writer(file).writerows(rows)


def metric(root):
    return refresh(root)["metrics"]["revenue"]


def call(root, name="investigate", **args):
    return Reader(root / "public/latest.json").call(
        "gnomon_" + name, {"metric": "revenue", **args}
    )


def test_revocation(shop):
    metric(shop)
    cfg = shop / "business.toml"
    cfg.write_text(cfg.read_text().replace("true", "false"))
    history = shop / "history"
    history.rename(shop / "prior")
    history.symlink_to(shop / "prior", target_is_directory=True)
    assert refresh(shop)["status"] == "withheld"
    assert call(shop)["status"] == "withheld"
    history.unlink()
    (shop / "prior").rename(history)
    assert not metric(shop)["contributions"]
    extra = shop / "public/private"
    extra.touch()
    assert refresh(shop)["status"] == "withheld"
    extra.unlink()
    assert call(shop)["status"] == "withheld"


def test_midnight(shop, monkeypatch):
    current = reader.now()
    stamps = iter([current, current + timedelta(days=1)])
    monkeypatch.setattr(publisher, "now", lambda: next(stamps))
    assert main(["refresh", str(shop)]) == 2
    assert call(shop)["status"] == "withheld"


@pytest.mark.skipif(os.name != "posix", reason="advisory locking test")
def test_publishers_serialize(shop, monkeypatch):
    started, release = threading.Event(), threading.Event()
    original = publisher.analyse

    def slow(*args):
        started.set()
        assert release.wait(5)
        return original(*args)

    monkeypatch.setattr(publisher, "analyse", slow)
    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(refresh, shop)
        assert started.wait(5)
        (shop / "business.toml").write_text("broken")
        second = pool.submit(refresh, shop)
        with pytest.raises(TimeoutError):
            second.result(timeout=0.1)
        release.set()
        assert first.result()["status"] == "published"
        assert second.result()["status"] == "withheld"
    assert call(shop)["status"] == "withheld"


@pytest.mark.parametrize("field", ["comparison", "forecast", "contributions"])
def test_private_fields_never_forwarded(shop, field):
    report = refresh(shop)
    report.pop("receipt")
    report["metrics"]["revenue"][field]["note"] = "private"
    report["receipt"] = fingerprint(report)
    (shop / "public/latest.json").write_text(json.dumps(report))
    result = call(shop, "outlook")
    assert result["status"] == "withheld" and "private" not in json.dumps(result)


def test_revision_pin(shop):
    old = refresh(shop)["receipt"]
    metric(shop)
    assert (
        call(shop, "check_change", percent=-12, expected_receipt=old)["reason"]
        == "revision_conflict"
    )
    current = call(shop)["receipt"]
    assert (
        call(shop, "check_change", percent=-12, expected_receipt=current)["verdict"]
        == "verified"
    )


def test_exact(shop):
    c = compare([Decimal(999999999999)] * 7 + [Decimal("999999999999.0001")] * 7)
    assert (
        Decimal(c["current"]) - Decimal(c["previous"])
        == Decimal(c["delta"])
        == Decimal(".0007")
    )
    assert (
        compare(
            [Decimal(0)] * 6
            + [Decimal(20000)]
            + [Decimal(0)] * 6
            + [Decimal("20399.99")]
        )["change_pct"]
        == 2
    )

    def tiny(rows):
        for row in rows[1:]:
            row[2] = "0"
        rows[-15][2] = "20000"
        rows[-1][2] = "20001"

    change(shop, tiny)
    metric(shop)
    assert call(shop, "check_change", percent=-0.005)["verdict"] == "incorrect"
    assert call(shop, "check_change", percent=0)["verdict"] == "incorrect"

    def rounded(rows):
        rows[-15][2] = "10000"
        rows[-1][2] = "10999.996"

    change(shop, rounded)
    metric(shop)
    assert call(shop, "check_change", percent="10.01")["verdict"] == "incorrect"


def test_monitoring(shop):
    def offset(rows):
        for row in rows[-14:]:
            if row[1] == "South":
                row[2] = str(int(row[2]) + 240)

    change(shop, offset)
    result = metric(shop)
    assert result["comparison"]["delta"] == 0 and result["warnings"] == [
        "segment_change"
    ]
    assert result["segment_days"]["North"]["days_lower"] == 7

    def concentrated(rows):
        for index, row in enumerate(rows[-14::2]):
            row[2] = str(int(row[2]) + 300 - (1050 if index < 2 else 0))

    change(shop, concentrated)
    assert metric(shop)["segment_days"]["North"]["days_lower"] == 2
    cfg = shop / "business.toml"
    cfg.write_text(cfg.read_text().replace("true", "false") + "segment_alert_pct=10\n")
    result = metric(shop)
    assert result["attention"] and "North" not in json.dumps(result)


def test_inactive(shop):
    def missing(rows):
        for row in rows[1:]:
            if row[1] == "North":
                row[2] = "0"

    change(shop, missing)
    assert "inactive_segment" in metric(shop)["warnings"]
    assert call(shop, "check_change", percent=6)["verdict"] == "insufficient_evidence"
    assert "unknown" in call(shop)["source_assurance"]
    with (shop / "business.toml").open("a") as f:
        f.write("min_active_days=2\n")
    assert metric(shop)["reason"] == "insufficient_activity"


def test_unit_and_suppression(shop):
    metric(shop)
    cfg = shop / "business.toml"
    contract = cfg.read_text()
    cfg.write_text(contract.replace("AUD", "USD"))
    assert metric(shop)["reason"] == "unit_mismatch"
    cfg.write_text(contract + "require_control=true\n")
    assert metric(shop)["reason"] == "control_required"
    cfg.write_text(contract + "min_contributors=5\n")
    assert metric(shop)["reason"] == "small_group"

    def labels(rows):
        rows[0].extend(["contributors", "unit"])
        for row in rows[1:]:
            row.extend(["6", "AUD"])

    change(shop, labels)
    assert metric(shop)["status"] == "ready"
    change(shop, lambda rows: rows[-1].__setitem__(-1, "EUR"))
    assert metric(shop)["reason"] == "unit_mismatch"


def test_segment_control(shop):
    (shop / "control.csv").write_bytes((shop / "stores.csv").read_bytes())
    with (shop / "business.toml").open("a") as f:
        f.write('segment_control="control.csv"\n')
    assert metric(shop)["segment_control"] == "matched"

    def swap(rows):
        rows[-1][2], rows[-2][2] = rows[-2][2], rows[-1][2]

    change(shop, swap)
    assert metric(shop)["reason"] == "segment_reconciliation_failed"


def test_fortnight(shop):
    change(shop, lambda rows: rows.pop(1))
    result = metric(shop)
    assert result["forecast"] is None and result["comparison"]["change_pct"] == -12
    assert call(shop, "outlook")["reason"] == "need_56_complete_days"


def test_archive(shop, monkeypatch):
    current = reader.now()
    monkeypatch.setattr(publisher, "now", lambda: current)
    first = refresh(shop)["receipt"]
    assert review(shop, first)["status"] == "withheld"
    current += timedelta(days=7)
    monkeypatch.setattr(reader, "now", lambda: current)

    def advance(rows):
        for i in range(7):
            for k in ("North", "South"):
                rows.append(
                    [str(current.date() - timedelta(days=7 - i)), k, "1000", ""]
                )

    change(shop, advance)
    latest = refresh(shop)["receipt"]
    scores = review(shop, first)
    assert scores["actual_receipt"] == latest
    assert scores["scores"]["revenue"]["absolute_error"]["weekly_repeat"] == 1680
    assert review(shop, "../private")["status"] == "withheld"


def test_migration(shop):
    def legacy(rows):
        for row, value in zip(rows[1:4], [".50", "1e3", " 45.20 "]):
            row[2] = value

    change(shop, legacy)
    assert main(["check", str(shop)]) == 0
    assert not (shop / "public").exists()
    assert metric(shop)["status"] == "ready"
    if os.path.isdir(".git") or os.path.isfile(".git"):
        for folder in [
            ".gnomon",
            "shared-state",
            "results",
            "gnomon-output",
            "inference_cache",
        ]:
            subprocess.run(
                ["git", "check-ignore", "-q", folder + "/old.json"], check=True
            )


def test_unpinned_follow_up_and_removed_breakdown(shop):
    session = Reader(shop / "public/latest.json")
    metric(shop)
    query = {"metric": "revenue"}
    assert session.call("gnomon_investigate", query)["contributions"]
    metric(shop)
    assert (
        session.call("gnomon_check_change", {**query, "percent": -12})["reason"]
        == "revision_conflict"
    )
    session.call("gnomon_metrics", {})
    assert (
        session.call("gnomon_check_change", {**query, "percent": -12})["verdict"]
        == "verified"
    )


def test_large_fraction_and_boundary(shop):
    def values(rows):
        for row in rows[1:]:
            row[2] = "0"
        rows[-15][2] = ".0001"
        rows[-1][2] = "1000000000000"

    change(shop, values)
    metric(shop)
    assert (
        call(shop, "check_change", percent="999999999999999928")["verdict"]
        == "incorrect"
    )
