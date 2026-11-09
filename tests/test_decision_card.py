"""The decision card compares the expected cost of expediting with waiting."""
import pytest

from gnomon import ForecastRequest, ForecastResult, InferenceEngine, TemporalLedger
from gnomon.decision_card import CARD_KIND, build_card, exceedance_probability, expected_excess, record_card
from gnomon.forecast_adapter import AdapterCapabilities, ForecastAdapterError
from gnomon.settlement import CostFile, Period, Replay, settle_decision

COSTS = CostFile.from_text("v1.yaml", "K: 1\nC: 2.0\nS: 10.0\n", {"K": 1, "C": 2.0, "S": 10.0})
# A uniform-looking forecast: demand between 0 and 100, level q at value 100q.
UNIFORM = {0.1: 10.0, 0.5: 50.0, 0.9: 90.0}


def card(**overrides):
    fields = dict(as_of="2026-02-01T00:00:00Z", subject={"order": "o-1"}, forecast_execution_id="exec-1",
                  forecast_cutoff="2026-02-01T00:00:00Z", quantiles=UNIFORM, stock_on_hand=50.0,
                  order_quantity=1000.0, costs=COSTS, p_no_receipt=0.6, p_receipt_shifts_in=0.5, scale=1.0)
    fields.update(overrides)
    return build_card(**fields)


def test_exceedance_probability_interpolates_and_is_flat_in_the_tails():
    assert exceedance_probability(UNIFORM, 50.0) == pytest.approx(0.5)
    assert exceedance_probability(UNIFORM, 70.0) == pytest.approx(0.3)
    assert exceedance_probability(UNIFORM, 5.0) == 1.0          # below the lowest quantile value
    assert exceedance_probability(UNIFORM, 10.0) == pytest.approx(0.9)
    assert exceedance_probability(UNIFORM, 90.0) == 0.0         # the top tail is flat at 90
    assert exceedance_probability({0.1: 0.0, 0.5: 0.0, 0.9: 8.0}, 0.0) == pytest.approx(0.5)   # a flat stretch at zero
    assert exceedance_probability({"0.1": 10, "0.5": 50, "0.9": 90}, 50) == pytest.approx(0.5)


def test_expected_excess_matches_hand_integration():
    # Above 50: the 0.5-0.9 segment contributes 0.4 * mean(0..40) = 8, the top tail 0.1 * 40 = 4.
    assert expected_excess(UNIFORM, 50.0) == pytest.approx(12.0)
    # Capped at 20: the segment contributes 0.4 * (200 + 20 * 20) / 40 = 6, the tail 0.1 * 20 = 2.
    assert expected_excess(UNIFORM, 50.0, cap=20.0) == pytest.approx(8.0)
    assert expected_excess(UNIFORM, 95.0) == 0.0
    assert expected_excess(UNIFORM, 0.0) == pytest.approx(0.1 * 10 + 0.4 * 30 + 0.4 * 70 + 0.1 * 90)
    assert expected_excess(UNIFORM, 50.0, cap=0.0) == 0.0
    assert expected_excess({0.2: 5.0, 0.8: 5.0}, 3.0) == pytest.approx(2.0)      # a point mass


def test_card_names_the_cheaper_action_and_shows_its_working():
    made = card()
    estimates = made["estimates"]
    assert made["kind"] == CARD_KIND and made["action_authorized"] is False
    assert estimates["p_demand_exceeds_stock"] == pytest.approx(0.5)
    assert estimates["p_stockout_if_wait"] == pytest.approx(0.3)
    assert estimates["expected_cost_wait"] == pytest.approx(0.6 * 10 * 12)             # 72
    assert estimates["expected_saving_from_expedite"] == pytest.approx(0.5 * 10 * 12)  # 60
    assert estimates["expected_cost_expedite"] == pytest.approx(2 + 72 - 60)
    assert made["action"] == "expedite" and made["cost_file"]["sha256"] == COSTS.sha256
    # Plenty of stock: nothing to save, so wait.
    assert card(stock_on_hand=95.0)["action"] == "wait"
    # The delivery is unlikely to be brought in by expediting: saving 0.01 * 10 * 12 = 1.2 < C.
    assert card(p_receipt_shifts_in=0.01)["action"] == "wait"
    # A small order can only cover a small shortfall: 0.5 * 10 * E[min(excess, 0.3)] < C.
    small = card(order_quantity=0.3)
    assert small["estimates"]["expected_shortfall_expedite_can_cover"] < 0.3 and small["action"] == "wait"
    # Scale divides the stockout cost.
    assert card(scale=100.0)["estimates"]["expected_cost_wait"] == pytest.approx(0.72)
    # A tie is not a saving: wait.
    assert card(p_receipt_shifts_in=2.0 / 120.0)["action"] == "wait"


def test_card_rejects_a_forecast_from_the_future_and_bad_inputs():
    with pytest.raises(ForecastAdapterError, match="after the decision's as-of time"):
        card(forecast_cutoff="2026-02-01T00:00:01Z")
    card(forecast_cutoff="2026-01-15T00:00:00+00:00")
    for bad in (dict(as_of="2026-02-01"), dict(forecast_execution_id=""), dict(stock_on_hand=-1.0),
                dict(p_no_receipt=1.2), dict(p_no_receipt=0.2, p_receipt_shifts_in=0.3), dict(scale=0.0),
                dict(quantiles={0.5: 1.0}), dict(quantiles={0.1: 5.0, 0.9: 4.0}), dict(quantiles={0.0: 1.0, 0.5: 2.0}),
                dict(order_quantity=float("nan"))):
        with pytest.raises(ForecastAdapterError):
            card(**bad)


def test_a_recorded_card_cites_its_forecast_and_settles_under_its_own_cost_file(tmp_path):
    ledger = TemporalLedger(tmp_path / "ledger.db")
    engine = InferenceEngine(ledger=ledger)
    engine.register("fixed", lambda r: ForecastResult(point=(50.0,), quantiles=(dict(UNIFORM),)),
                    capabilities=AdapterCapabilities(quantiles=True), revision="t1")
    execution = engine.forecast("fixed", ForecastRequest(history=(1.0, 2.0), horizon=1, quantiles=(0.1, 0.5, 0.9),
                                                         cutoff="2026-02-01T00:00:00Z"))
    made = card(forecast_execution_id=execution.execution_id, quantiles=dict(execution.result.quantiles[0]))
    decision_id = record_card(ledger, made)
    stored = ledger.decision(decision_id)
    assert stored["execution_ids"] == [execution.execution_id]
    assert stored["policy"]["cost_file"] == COSTS.reference() and stored["action"]["action"] == "expedite"
    assert stored["inputs"]["as_of"] == "2026-02-01T00:00:00Z" and stored["inputs"]["stock_on_hand"] == 50.0
    replay = Replay(opening_stock=50, periods=(Period(demand=70), Period(demand=5, receipts=40)))
    settled = settle_decision(ledger, decision_id, replay, COSTS, source_available_at="2026-04-01T00:00:00Z")
    assert settled["total_cost"] == 2.0 and settled["cost_if_wait"] == 200.0
    with pytest.raises(ForecastAdapterError, match="unknown execution|execution"):
        record_card(ledger, card(forecast_execution_id="not-a-real-execution"))
    with pytest.raises(ForecastAdapterError, match="decision_card/1"):
        record_card(ledger, {"kind": "other"})
