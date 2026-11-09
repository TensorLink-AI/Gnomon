"""Saved Ephemeris artifacts replay as a provider and never reach the network."""
import json

import pytest

from gnomon import ForecastRequest, InferenceEngine, TemporalLedger
from gnomon.ephemeris_artifact import REPLAY_REVISION, ArtifactReplayProvider
from gnomon.forecast_adapter import ForecastAdapterError

LEVELS = (0.1, 0.5, 0.9)


def artifact(artifact_id="a-1", histories=((3, 4, 5), (10, 0, 20)), ids=("s1", "s2"), horizon=1, shift=0.0):
    return {
        "kind": "ephemeris.forecast", "schema_version": "1", "artifact_id": artifact_id,
        "created_at": "2026-11-09T00:00:00.000Z", "request_sha256": "abc",
        "request": {"mode": "explicit", "model": "chronos2", "horizon": horizon, "quantiles": list(LEVELS),
                    "series": [{"values": list(h), "freq": "MS"} for h in histories]},
        "response": {"forecasts": [{"quantiles": {str(q): [h[-1] * (0.5 + q) + shift] * horizon for q in LEVELS}}
                                   for h in histories],
                     "meta": {"models_used": ["chronos2"], "billing": {"settled_mc": "2000", "balance_mc": "5"}}},
        "context": {"series": [{"series_id": s} for s in ids]},
        "transport": {"idempotency_key": "key-1"},
    }


def request(series_id="s1", history=(3, 4, 5), **overrides):
    fields = dict(history=tuple(float(v) for v in history), horizon=1, quantiles=LEVELS, frequency="MS",
                  series_id=series_id, cutoff="2026-11-01T00:00:00Z")
    fields.update(overrides)
    return ForecastRequest(**fields)


def test_replay_returns_the_saved_quantiles_and_says_where_they_came_from():
    provider = ArtifactReplayProvider([artifact()])
    assert len(provider) == 2
    result = provider.forecast(request("s2", (10, 0, 20)))
    assert result.point == (20.0,) and result.quantiles == ({0.1: 12.0, 0.5: 20.0, 0.9: 28.0},)
    assert result.series_id == "s2"
    meta = result.metadata
    assert (meta["source"], meta["artifact_id"], meta["series_index"], meta["idempotency_key"], meta["model"]) == \
        ("artifact_replay", "a-1", 1, "key-1", "chronos2")
    assert meta["billing"]["settled_mc"] == "2000"


def test_replay_refuses_anything_it_does_not_hold():
    provider = ArtifactReplayProvider([artifact()])
    assert provider.covers(request()) and not provider.covers(request("s1", (3, 4, 6)))
    for bad in (request("s1", (3, 4, 6)),                    # one history value differs
                request("s2", (3, 4, 5)),                    # right history, wrong series
                request("s1", frequency="W"), request("s1", horizon=2),
                request("s1", quantiles=(0.05, 0.5))):       # a level the artifact does not hold
        with pytest.raises(ForecastAdapterError, match="no saved artifact|requested quantiles"):
            provider.forecast(bad)


def test_two_artifacts_for_the_same_series_are_refused_but_a_repeat_of_one_is_fine():
    ArtifactReplayProvider([artifact(), artifact()])
    with pytest.raises(ForecastAdapterError, match="refuses to choose"):
        ArtifactReplayProvider([artifact(), artifact("a-2", shift=1.0)])
    with pytest.raises(ForecastAdapterError, match="v1 artifact"):
        ArtifactReplayProvider([{"kind": "ephemeris.submission", "schema_version": "1"}])
    multivariate = artifact()
    multivariate["request"]["series"][0]["values"] = [[1, 2], [3, 4]]
    with pytest.raises(ForecastAdapterError, match="univariate"):
        ArtifactReplayProvider([multivariate])


def test_directory_loading_skips_receipts_and_replayed_forecasts_are_recorded(tmp_path):
    (tmp_path / "b01.forecast.json").write_text(json.dumps(artifact()))
    (tmp_path / "b01.forecast.json.submission.json").write_text(json.dumps({"kind": "ephemeris.submission"}))
    (tmp_path / "MANIFEST.json").write_text(json.dumps([1, 2]))
    provider = ArtifactReplayProvider.from_directory(tmp_path)
    assert len(provider) == 2
    ledger = TemporalLedger(tmp_path / "ledger.db")
    engine = InferenceEngine(ledger=ledger)
    name = provider.register(engine)
    execution = engine.forecast(name, request())
    assert execution.revision == REPLAY_REVISION and execution.result.point == (5.0,)
    assert ledger.execution(execution.execution_id)["provider"] == name
    # A decision can now cite the replayed forecast.
    decision_id = ledger.record_decision(execution_ids=[execution.execution_id], policy={}, inputs={}, action={})
    assert ledger.decision(decision_id)["execution_ids"] == [execution.execution_id]
