import csv
import json
from datetime import UTC, datetime, timedelta

import pytest

from gnomon.cli import main
from gnomon.market import HOUR, MarketReader, read_bars, score, sessions, snapshot
from gnomon.reader import fingerprint

T = datetime(2025, 1, 1, tzinfo=UTC)


def make(path, skip=None):
    with path.open("w") as stream:
        w = csv.writer(stream)
        w.writerow(["time", "symbol", "close", "available_at"])
        for i in range(-47, 49):
            if i != skip:
                w.writerow([T + i * HOUR, "BTC", 100 + i, T + i * HOUR])
        w.writerow([T, "BTC", 300, T + timedelta(minutes=5)])


def test_revision_and_asof(tmp_path):
    p = tmp_path / "data.csv"
    make(p)
    b, f = read_bars(p, "BTC", T)
    assert len(b) == 48 and b[-1][2] == 100
    assert read_bars(p, "BTC", T + timedelta(minutes=5))[0][-1][2] == 300
    r = snapshot("BTC", T, b, f)
    with pytest.raises(ValueError):
        score(r, p, T + 47 * HOUR)
    assert score(r, p, T + 48 * HOUR)["mae"] == 24.5
    assert not score(r, p, T + 48 * HOUR)["created_before_first_target"]


def test_explicit_sessions_only(tmp_path):
    p = tmp_path / "data.csv"
    make(p, -4)
    with pytest.raises(ValueError):
        read_bars(p, "BTC", T)
    with p.open("a") as stream:
        csv.writer(stream).writerow([T - 48 * HOUR, "BTC", 101, T])
    cal = tmp_path / "calendar"
    cal.write_text(
        "\n".join((T + i * HOUR).isoformat() for i in range(-48, 49) if i != -4)
    )
    assert len(read_bars(p, "BTC", T, cal)[0]) == 48
    assert sessions([datetime(2025, 1, 2, 16, tzinfo=UTC)]) == [[False, False, True]]


def test_market_reader_pinned(tmp_path):
    p = tmp_path / "data.csv"
    make(p)
    out = tmp_path / "forecast"
    cmd = [
        "market",
        str(p),
        "--symbol",
        "BTC",
        "--as-of",
        T.isoformat(),
        "--out",
        str(out),
    ]
    assert main(cmd) == 0
    assert main(cmd) == 2
    r = json.loads(out.read_text())
    pin = r.pop("receipt")
    reader = MarketReader(out, pin)
    assert reader.call("gnomon_market_forecast", {})["stale"]
    assert reader.call("gnomon_market_forecast", {"path": "x"}) == {
        "status": "unscored"
    }
    with pytest.raises(ValueError):
        MarketReader(out, "wrong")
    assert (
        main(
            [
                "market-score",
                str(out),
                "--actuals",
                str(p),
                "--as-of",
                (T + 48 * HOUR).isoformat(),
                "--pin",
                pin,
            ]
        )
        == 0
    )
    r["private"] = "must never appear"
    r["receipt"] = fingerprint(r)
    out.write_text(json.dumps(r))
    with pytest.raises(ValueError):
        MarketReader(out, r["receipt"])
