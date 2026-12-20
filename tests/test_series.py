import json

import pytest

from gnomon.cli import main


@pytest.fixture
def batch(tmp_path):
    source = tmp_path / "history.csv"
    actual = tmp_path / "actual.csv"
    out = tmp_path / "forecast.json"
    source.write_text(
        "time,value\n" + "".join(f"2026-01-{i:02},{i % 2}\n" for i in range(1, 15))
    )
    actual.write_text("time,value\n2026-01-15,1\n2026-01-16,0\n")
    identity = ["--series", "BTCUSD", "--unit", "USD"]
    return (
        [
            "forecast",
            str(source),
            *identity,
            "--horizon",
            "2",
            "--season",
            "2",
            "--out",
            str(out),
        ],
        ["score", str(out), *identity, "--actuals", str(actual)],
    )


def test_matched_walk_forward(batch, tmp_path, capsys):
    forecast, score = batch
    extra = tmp_path / "external.csv"
    extra.write_text(
        "origin,time,prediction,model,series,unit\n2026-01-14,2026-01-15,3,test,BTCUSD,USD\n2026-01-14,2026-01-16,0,test,BTCUSD,USD\n"
    )
    assert main([*forecast, "--external", str(extra)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["backtest"][0]["origin"].startswith("2026-01-08")
    assert report["mae"] == {
        "last_value": "0.5000000000",
        "seasonal_naive": 0,
        "trailing_median": "0.5000000000",
    }
    assert main(forecast) == 2
    capsys.readouterr()
    assert main(score) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["mae"] == {**report["mae"], "test": 1}
    assert result["receipt"] == report["receipt"]
    assert main([*score, "--unit", "AUD"]) == 2
    (tmp_path / "actual.csv").write_text("time,value\n2026-01-16,1\n2026-01-17,0\n")
    assert main(score) == 2


@pytest.mark.parametrize(
    "old,new",
    [
        ("01-04", "01-05"),
        ("01-04,0", "01-04,NaN"),
        ("01-04,0\n", ""),
        ("time,value", "time,time"),
    ],
)
def test_bad_history(batch, tmp_path, old, new):
    path = tmp_path / "history.csv"
    path.write_text(path.read_text().replace(old, new))
    assert main(batch[0]) == 2
    assert not (tmp_path / "forecast.json").exists()


def test_edited_receipt_and_private_output(batch, tmp_path):
    forecast, score = batch
    public = tmp_path / "public"
    public.mkdir()
    assert main([*forecast, "--out", str(public / "raw.json")]) == 2
    assert not list(public.iterdir())
    assert main(forecast) == 0
    file = tmp_path / "forecast.json"
    data = json.loads(file.read_text())
    data["predictions"]["last_value"] = [1, 0]
    file.write_text(json.dumps(data))
    assert main(score) == 2


@pytest.mark.parametrize("field", ["origin", "series", "unit", "time", "model"])
def test_reject_misaligned_exports(batch, tmp_path, field):
    path = tmp_path / "external.csv"
    row = {
        "origin": "2026-01-14",
        "time": "2026-01-15",
        "prediction": "1",
        "model": "test",
        "series": "BTCUSD",
        "unit": "USD",
    }
    second = {**row, "time": "2026-01-16"}
    second[field] = "2026-01-17"
    path.write_text(
        ",".join(row)
        + "\n"
        + ",".join(row.values())
        + "\n"
        + ",".join(second.values())
        + "\n"
    )
    assert main([*batch[0], "--external", str(path)]) == 2


@pytest.mark.parametrize(
    "first",
    ["2026-01-15T00:00:00.0000009Z", "2026-01-15T02:00+01:60", "2026-01-15X00:00Z"],
)
def test_strict_target_times(batch, tmp_path, first):
    forecast, score = batch
    assert main(forecast) == 0
    (tmp_path / "actual.csv").write_text(f"time,value\n{first},1\n2026-01-16,0\n")
    assert main(score) == 2


def test_precision_and_revisions(batch, tmp_path, capsys):
    from decimal import Decimal

    forecast, score = batch
    assert main(forecast) == 0
    capsys.readouterr()
    path = tmp_path / "actual.csv"
    path.write_text("time,value\n2026-01-15T10:00+10:00,0.0000000001\n2026-01-16,0\n")
    assert main(score) == 0
    result = json.loads(capsys.readouterr().out)
    assert Decimal(result["mae"]["last_value"]) == Decimal("5e-11")
    path.write_text("time,value\n2026-01-15,0\n2026-01-16,0\n")
    assert main(score) == 0
    assert json.loads(capsys.readouterr().out)["actuals_hash"] != result["actuals_hash"]


def test_minimum_history_and_private_tree(batch, tmp_path):
    forecast, _ = batch
    assert main([*forecast, "--season", "5"]) == 2
    folder = tmp_path / "public" / "internal"
    folder.mkdir(parents=True)
    assert main([*forecast, "--out", str(folder / "data.json")]) == 2
    assert not list(folder.iterdir())
    assert main([*forecast, "--season", "4"]) == 0


@pytest.mark.parametrize(
    "bad",
    [
        {"predictions": {}},
        {"dates": ["2026-01-15T00:00:00+00:00", "2026-01-15T00:00:00+00:00"]},
        {"origin": "2026-01-17"},
        {
            "predictions": {
                "last_value": "00",
                "trailing_median": [1, 1],
                "seasonal_naive": [1, 0],
            }
        },
    ],
)
def test_invalid_structure_with_matching_checksum(batch, tmp_path, bad):
    from gnomon.reader import fingerprint

    forecast, score = batch
    assert main(forecast) == 0
    path = tmp_path / "forecast.json"
    obj = json.loads(path.read_text())
    obj.pop("receipt")
    obj.update(bad)
    obj["receipt"] = fingerprint(obj)
    path.write_text(json.dumps(obj))
    assert main(score) == 2


def test_duplicate_input_keys(batch, tmp_path):
    forecast, score = batch
    assert main(forecast) == 0
    path = tmp_path / "forecast.json"
    path.write_text('{"series":"other",' + path.read_text()[1:])
    assert main(score) == 2


def test_future_change_cannot_influence_earlier_folds(batch, tmp_path, capsys):
    forecast, _ = batch
    assert main(forecast) == 0
    first = json.loads(capsys.readouterr().out)
    history = tmp_path / "history.csv"
    history.write_text(history.read_text().replace("01-14,0", "01-14,1000"))
    assert main([*forecast, "--out", str(tmp_path / "second.json")]) == 0
    second = json.loads(capsys.readouterr().out)
    assert first["backtest"][:-1] == second["backtest"][:-1]
    assert first["backtest"][-1] != second["backtest"][-1]
