"""A card corrects its stated saving from the settled record of earlier cards, as of its own time."""
import pytest

from gnomon import TemporalLedger
from gnomon.card_memory import MEMORY_RULE, apply_memory, fitted_value, isotonic_fit, saving_record
from gnomon.decision_card import build_card, record_card
from gnomon.forecast_adapter import ForecastAdapterError
from gnomon.settlement import CostFile, Period, Replay, settle_decision

COSTS = CostFile.from_text("v1.yaml", "K: 1\nC: 2.0\nS: 10.0\n", {"K": 1, "C": 2.0, "S": 10.0})
OTHER = CostFile.from_text("v2.yaml", "K: 1\nC: 2.0\nS: 40.0\n", {"K": 1, "C": 2.0, "S": 40.0})
UNIFORM = {0.1: 10.0, 0.5: 50.0, 0.9: 90.0}


def test_isotonic_fit_pools_violations_and_keeps_order():
    assert isotonic_fit([(1, 1.0), (2, 2.0), (3, 3.0)]) == [(1.0, 1.0), (2.0, 2.0), (3.0, 3.0)]
    # 3 then 1 violates the order, so they pool to their mean.
    assert isotonic_fit([(1, 3.0), (2, 1.0), (3, 5.0)]) == [(2.0, 2.0), (3.0, 5.0)]
    # Equal x values are one point; everything decreasing pools into one step.
    assert isotonic_fit([(1, 0.0), (1, 4.0), (2, 1.0)]) == [(2.0, pytest.approx(5.0 / 3))]
    fit = isotonic_fit([(0.0, 0.0)] * 90 + [(1.0, 0.0)] * 5 + [(1.0, 10.0)] * 5 + [(4.0, 8.0)])
    assert [round(v, 3) for _, v in fit] == [0.0, 5.0, 8.0]
    assert fitted_value(fit, 0.0) == 0.0 and fitted_value(fit, 0.5) == 5.0 and fitted_value(fit, 99.0) == 8.0
    with pytest.raises(ForecastAdapterError):
        fitted_value([], 1.0)


def card(as_of="2026-02-01T00:00:00Z", stock=50.0, costs=COSTS, arm="a"):
    return build_card(as_of=as_of, subject={"order": "o", "arm": arm}, forecast_execution_id="x",
                      forecast_cutoff=as_of, quantiles=UNIFORM, stock_on_hand=stock, order_quantity=1000.0,
                      costs=costs, p_no_receipt=0.6, p_receipt_shifts_in=0.5)


def record_and_settle(ledger, made, replay, costs, available_at):
    decision_id = ledger.record_decision(      # no real execution behind these cards, so record directly
        execution_ids=[], policy={"kind": made["kind"], "rule": made["rule"], "cost_file": made["cost_file"]},
        inputs={"kind": made["kind"], "as_of": made["as_of"], "subject": made["subject"]},
        action={"action": made["action"], "estimates": made["estimates"]})
    if replay is not None:
        settle_decision(ledger, decision_id, replay, costs, source_available_at=available_at)
    return decision_id


def test_the_record_holds_only_what_was_settled_and_visible(tmp_path):
    ledger = TemporalLedger(tmp_path / "ledger.db")
    late = Replay(opening_stock=50, periods=(Period(demand=70), Period(demand=5, receipts=40)))     # expediting saves 200
    on_time = Replay(opening_stock=50, periods=(Period(demand=70, receipts=40), Period(demand=5)))  # saves nothing
    record_and_settle(ledger, card("2026-02-01T00:00:00Z"), late, COSTS, "2026-04-01T00:00:00Z")
    record_and_settle(ledger, card("2026-02-01T00:00:00Z", stock=80.0), on_time, COSTS, "2026-04-01T00:00:00Z")
    record_and_settle(ledger, card("2026-03-01T00:00:00Z"), late, COSTS, "2026-05-01T00:00:00Z")
    record_and_settle(ledger, card("2026-03-01T00:00:00Z"), None, COSTS, None)                       # never settled
    record_and_settle(ledger, card("2026-02-01T00:00:00Z", costs=OTHER), late, OTHER, "2026-04-01T00:00:00Z")
    record_and_settle(ledger, card("2026-02-01T00:00:00Z", arm="b"), late, COSTS, "2026-04-01T00:00:00Z")

    def read(as_of, **kw):
        return sorted(saving_record(ledger, as_of=as_of, cost_file_sha256=COSTS.sha256, **kw))
    assert read("2026-03-31T00:00:00Z") == []                                  # nothing settled yet
    april = read("2026-04-01T00:00:00Z", subject={"arm": "a"})
    assert [round(realised) for _, realised in april] == [0, 200]             # the two February cards
    assert april[1][0] == pytest.approx(60.0)                                  # stated: 0.5 * 10 * 12
    assert len(read("2026-05-01T00:00:00Z", subject={"arm": "a"})) == 3
    assert len(read("2026-05-01T00:00:00Z")) == 4                              # without the filter, arm b's card too
    assert len(saving_record(ledger, as_of="2026-05-01T00:00:00Z", cost_file_sha256=OTHER.sha256)) == 1
    # The ledger read itself hides outcomes that were not yet available.
    seen = ledger.decisions_as_of("decision_card/1", source_as_of="2026-04-15T00:00:00Z")
    assert len(seen) == 6 and sum(bool(d["outcomes"]) for d in seen) == 4
    with pytest.raises(ForecastAdapterError):
        ledger.decisions_as_of("", source_as_of="2026-04-15T00:00:00Z")
    with pytest.raises(ForecastAdapterError):
        ledger.decisions_as_of("decision_card/1", source_as_of="2026-04-15")


def test_memory_overrules_a_card_whose_kind_has_not_paid_off():
    made = card()                                                              # states a saving of 60, so: expedite
    assert made["action"] == "expedite"
    few = apply_memory(made, [(60.0, 0.0)] * 5)
    assert few["action"] == "expedite" and few["memory"]["used"] is False and few["rule"] == made["rule"]
    # A long record in which cards stating about 60 delivered almost nothing.
    poor = apply_memory(made, [(60.0, 0.0)] * 99 + [(60.0, 100.0)])
    assert poor["memory"]["corrected_saving"] == pytest.approx(1.0) and poor["action"] == "wait"
    assert poor["rule"] == MEMORY_RULE and poor["memory"]["records"] == 100
    # The same card when its kind has paid off stays an expedite.
    assert apply_memory(made, [(60.0, 50.0)] * 100)["action"] == "expedite"
    # And a card stating little is lifted when low stated savings have in fact delivered.
    low = card(stock=89.0)
    assert low["action"] == "wait" and apply_memory(low, [(0.0, 9.0)] * 100)["action"] == "expedite"
    assert made["action"] == "expedite" and "memory" not in made              # the original card is untouched
    with pytest.raises(ForecastAdapterError):
        apply_memory({"kind": "other"}, [])


def test_a_recorded_card_keeps_its_memory(tmp_path):
    from gnomon import ForecastRequest, ForecastResult, InferenceEngine
    from gnomon.forecast_adapter import AdapterCapabilities
    ledger = TemporalLedger(tmp_path / "ledger.db")
    engine = InferenceEngine(ledger=ledger)
    engine.register("fixed", lambda r: ForecastResult(point=(50.0,), quantiles=(dict(UNIFORM),)),
                    capabilities=AdapterCapabilities(quantiles=True), revision="t1")
    execution = engine.forecast("fixed", ForecastRequest(history=(1.0, 2.0), horizon=1, quantiles=(0.1, 0.5, 0.9)))
    made = {**card(), "forecast": {"execution_id": execution.execution_id, "cutoff": "2026-02-01T00:00:00Z", "levels": 3}}
    stored = ledger.decision(record_card(ledger, apply_memory(made, [(60.0, 0.0)] * 100)))
    assert stored["action"]["action"] == "wait" and stored["action"]["memory"]["used"] is True
    assert stored["policy"]["rule"] == MEMORY_RULE
