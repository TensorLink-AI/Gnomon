import json
from datetime import date, timedelta

import pytest

from gnomon.cli import main
from gnomon.publisher import demo, refresh
from gnomon.shadow import decide, review_shadow


def route(previous, offset, pct, segment=None, **limits):
    metric = {
        "status": "ready",
        "warnings": [],
        "attention": pct is not None,
        "comparison": {"current": 100},
    }
    return decide(
        date(2026, 1, 1) + timedelta(days=offset),
        metric,
        {} if pct is None else {segment: pct},
        previous,
        limits,
    )


def test_cooldown_from_last_interruption():
    state, new = route({}, 0, -10)
    assert new["reasons"] == ["total_down_new"]
    for i in range(1, 7):
        state, info = route(state, i, "-19.9999")
        assert info["baseline"] and not info["would_interrupt"]
    assert route(state, 7, -11)[1]["reasons"] == ["total_down_reminder"]
    assert route(state, 7, -20)[1]["reasons"] == ["total_down_worsening"]
    assert route(state, 7, 11)[1]["reasons"] == ["total_up_reversal"]
    assert route(state, 7, -11, "Private")[1]["reasons"] == ["segment_down_new"]
    state, info = route(state, 7, None)
    assert not state and info["reasons"] == ["cleared"]


def test_private_and_receipt_bound(tmp_path, capsys):
    root = tmp_path / "shop"
    demo(root)
    cfg = root / "business.toml"
    cfg.write_text(
        cfg.read_text().replace(
            "publish_segments = true",
            "publish_segments = false\nsegment_alert_pct = 10",
        )
    )
    old = refresh(root)
    assert not (root / ".gnomon").exists()
    for _ in range(2):
        assert main(["refresh", str(root), "--shadow"]) == 1
        result = json.loads(capsys.readouterr().out)
        assert result["metrics"] == old["metrics"]
        assert "shadow" not in json.dumps(result)
    assert (
        main(["shadow", str(root), "--label", result["receipt"], "revenue", "action"])
        == 0
    )
    trial = json.loads(capsys.readouterr().out)
    assert trial["history"]["metric_days"] == trial["history"]["labelled"] == 1
    assert trial["metrics"]["revenue"]["outcome"] == "action"
    assert b"North" not in (root / ".gnomon/shadow.sqlite3").read_bytes()
    assert [p.name for p in (root / "public").iterdir()] == ["latest.json"]
    refresh(root)
    assert review_shadow(root)["status"] == "no_current_comparison"


def test_holds_and_limits(tmp_path, capsys):
    root = tmp_path / "shop"
    demo(root)
    path = root / "shadow.toml"
    path.write_text("[revenue]\nmin_total=13000")
    refresh(root, shadow=True)
    assert review_shadow(root)["metrics"]["revenue"]["level"] == "critical"
    (root / "stores.csv").unlink()
    assert main(["refresh", str(root), "--shadow"]) == 2
    assert review_shadow(root)["metrics"]["revenue"]["level"] == "critical"
    path.write_text("[revenue]\nmin_total=nan")
    assert main(["refresh", str(root), "--shadow"]) == 2
    assert "Shadow comparison unavailable" in capsys.readouterr().err
    assert review_shadow(root)["metrics"] == {}


@pytest.mark.parametrize(
    "limits",
    [{"min_total": 101}, {"max_total": 99}, {"always_interrupt_declines": True}],
)
def test_guardrails_bypass_cooldown(limits):
    prior, _ = route({}, 0, -10)
    assert route(prior, 1, -10, **limits)[1]["would_interrupt"]
