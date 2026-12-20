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
