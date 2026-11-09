"""Settlement replays an expedite-or-wait decision against realised demand and receipts."""
import pytest

from gnomon import TemporalLedger
from gnomon.forecast_adapter import ForecastAdapterError
from gnomon.settlement import (SETTLEMENT_KIND, CostFile, Period, Replay, expedited_receipts, settle,
                               settle_decision, units_short)

TEXT = "K: 1\nC: 2.0\nS: 10.0\n"
COSTS = CostFile.from_text("v1.yaml", TEXT, {"K": 1, "C": 2.0, "S": 10.0})


def test_cost_file_is_tied_to_its_text_and_validated():
    assert COSTS.reference() == {"name": "v1.yaml", "sha256": COSTS.sha256, "K": 1, "C": 2.0, "S": 10.0}
    assert CostFile.from_text("v1.yaml", TEXT + " ", {"K": 1, "C": 2.0, "S": 10.0}).sha256 != COSTS.sha256
    for bad in ({"K": 1, "C": 2.0}, {"K": 0, "C": 2.0, "S": 1.0}, {"K": 1.5, "C": 2.0, "S": 1.0},
                {"K": 1, "C": -1.0, "S": 1.0}, {"K": 1, "C": 2.0, "S": float("nan")}, {"K": True, "C": 1, "S": 1}):
        with pytest.raises(ForecastAdapterError):
            CostFile.from_text("bad.yaml", TEXT, bad)


def test_waiting_is_short_when_the_receipt_misses_the_scored_period():
    # 10 on hand, demand 25 next period, 40 arrives the period after.
    replay = Replay(opening_stock=10, periods=(Period(demand=25), Period(demand=5, receipts=40)))
    assert units_short(replay) == 15
    assert expedited_receipts(replay, 1) == (40.0, 0.0)
    result = settle("wait", replay, COSTS)
    assert result["kind"] == SETTLEMENT_KIND and result["action_authorized"] is False
    assert (result["units_short"], result["expedite_cost"], result["stockout_cost"], result["total_cost"]) == (15, 0.0, 150.0, 150.0)
    assert (result["cost_if_wait"], result["cost_if_expedite"]) == (150.0, 2.0)
    expedited = settle("expedite", replay, COSTS)
    assert (expedited["units_short"], expedited["expedite_cost"], expedited["total_cost"]) == (0, 2.0, 2.0)
    assert expedited["cost_file"]["sha256"] == COSTS.sha256


def test_a_partial_receipt_only_covers_what_it_brings():
    replay = Replay(opening_stock=10, periods=(Period(demand=25), Period(demand=5, receipts=6)))
    assert settle("expedite", replay, COSTS)["units_short"] == 9          # 15 short, 6 arrive early


def test_expediting_changes_nothing_when_the_receipt_is_already_due_or_too_far_out():
    on_time = Replay(opening_stock=0, periods=(Period(demand=8, receipts=5), Period(demand=5, receipts=40)))
    assert expedited_receipts(on_time, 1) == (5.0, 40.0)                  # cannot arrive before the first period
    assert settle("expedite", on_time, COSTS)["units_short"] == settle("wait", on_time, COSTS)["units_short"] == 3
    late = Replay(opening_stock=0, periods=(Period(demand=8), Period(demand=8), Period(demand=8, receipts=40)))
    assert expedited_receipts(late, 1) == (0.0, 40.0, 0.0)                # moves, but not into the scored period
    assert settle("expedite", late, COSTS)["units_short"] == 8
    assert expedited_receipts(late, 2) == (40.0, 0.0, 0.0)
    never = Replay(opening_stock=0, periods=(Period(demand=8), Period(demand=8)))
    assert expedited_receipts(never, 1) == (0.0, 0.0)
    assert settle("expedite", never, COSTS)["total_cost"] == 2.0 + 10.0 * 8


def test_scale_scored_periods_and_adjustments():
    replay = Replay(opening_stock=10, periods=(Period(demand=25), Period(demand=5, receipts=40)), scale=30)
    assert settle("wait", replay, COSTS)["stockout_cost"] == pytest.approx(10.0 * 15 / 30)
    two = Replay(opening_stock=10, periods=(Period(demand=25), Period(demand=25), Period(demand=1, receipts=40)),
                 scored_periods=2)
    assert units_short(two) == 15 + 25
    assert units_short(two, expedited_receipts(two, 1)) == 15            # arrives in the second scored period
    lost = Replay(opening_stock=10, periods=(Period(demand=6, adjustment=-7),))
    assert units_short(lost) == 3                                         # 7 written off, 3 left to serve 6
    wiped = Replay(opening_stock=2, periods=(Period(demand=4, adjustment=-9),))
    assert units_short(wiped) == 4                                        # stock cannot go below zero


def test_invalid_inputs_are_rejected():
    period = Period(demand=1)
    for build in (lambda: Period(demand=-1), lambda: Period(demand=float("inf")), lambda: Period(demand=1, receipts=-2),
                  lambda: Replay(opening_stock=-1, periods=(period,)), lambda: Replay(opening_stock=1, periods=()),
                  lambda: Replay(opening_stock=1, periods=(period,), scored_periods=2),
                  lambda: Replay(opening_stock=1, periods=(period,), scale=0)):
        with pytest.raises(ForecastAdapterError):
            build()
    with pytest.raises(ForecastAdapterError, match="expedite, wait"):
        settle("hold", Replay(opening_stock=1, periods=(period,)), COSTS)


def test_settling_a_recorded_decision_appends_an_outcome_visible_only_after_it_was_known(tmp_path):
    ledger = TemporalLedger(tmp_path / "ledger.db")
    decision_id = ledger.record_decision(
        execution_ids=[], policy={"kind": "test", "cost_file": COSTS.reference()},
        inputs={"as_of": "2026-01-31T00:00:00Z"}, action={"action": "expedite", "action_authorized": False})
    replay = Replay(opening_stock=10, periods=(Period(demand=25), Period(demand=5, receipts=40)))
    result = settle_decision(ledger, decision_id, replay, COSTS, source_available_at="2026-03-31T00:00:00Z")
    assert result["total_cost"] == 2.0 and result["decision_id"] == decision_id
    stored = ledger.decision(decision_id)
    assert [o["outcome"]["total_cost"] for o in stored["outcomes"]] == [2.0]
    assert stored["outcomes"][0]["outcome_id"] == result["outcome_id"]
    assert ledger.decision(decision_id, source_as_of="2026-02-28T00:00:00Z")["outcomes"] == []


def test_settlement_refuses_a_different_cost_file(tmp_path):
    ledger = TemporalLedger(tmp_path / "ledger.db")
    decision_id = ledger.record_decision(execution_ids=[], policy={"cost_file": COSTS.reference()},
                                         inputs={}, action={"action": "wait"})
    other = CostFile.from_text("v1_high.yaml", "K: 1\nC: 2.0\nS: 40.0\n", {"K": 1, "C": 2.0, "S": 40.0})
    replay = Replay(opening_stock=1, periods=(Period(demand=1),))
    with pytest.raises(ForecastAdapterError, match="different cost file"):
        settle_decision(ledger, decision_id, replay, other, source_available_at="2026-03-31T00:00:00Z")
    assert ledger.decision(decision_id)["outcomes"] == []
