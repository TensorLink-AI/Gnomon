"""Replay saved Ephemeris forecast artifacts as a provider, with no network access.

The Ephemeris CLI saves every paid forecast as an ``ephemeris.forecast`` v1
artifact holding the exact request, the response and the billing record. This
provider serves forecasts from such artifacts only. A request that no saved
artifact covers is an error: replay never buys a forecast, so an evaluation
cannot spend credits or silently mix fresh and cached results.

Registered with an ``InferenceEngine``, each replayed forecast is recorded in
the ledger like any other execution and can be linked from a decision.
"""

from __future__ import annotations

import json
from pathlib import Path

from .forecast_adapter import AdapterCapabilities, ForecastAdapterError, ForecastRequest, ForecastResult

ARTIFACT_KIND = "ephemeris.forecast"
REPLAY_REVISION = "ephemeris-artifact-replay/1"


def _key(series_id, values, frequency, horizon) -> tuple:
    return (series_id, tuple(float(v) for v in values), frequency, int(horizon))


class ArtifactReplayProvider:
    capabilities = AdapterCapabilities(quantiles=True)
    revision = REPLAY_REVISION

    def __init__(self, artifacts: list[dict]):
        self._index: dict[tuple, tuple[dict, int]] = {}
        for artifact in artifacts:
            self._add(artifact)

    @classmethod
    def from_directory(cls, directory: str | Path) -> "ArtifactReplayProvider":
        """Load every forecast artifact in a directory; other JSON files (receipts, manifests) are ignored."""
        artifacts = []
        for path in sorted(Path(directory).glob("*.json")):
            try:
                loaded = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                raise ForecastAdapterError(f"unreadable JSON in artifact directory: {path.name}") from None
            if isinstance(loaded, dict) and loaded.get("kind") == ARTIFACT_KIND:
                artifacts.append(loaded)
        return cls(artifacts)

    def __len__(self) -> int:
        return len(self._index)

    def _add(self, artifact: dict) -> None:
        if not isinstance(artifact, dict) or artifact.get("kind") != ARTIFACT_KIND \
                or str(artifact.get("schema_version")) != "1":
            raise ForecastAdapterError("not an ephemeris.forecast v1 artifact")
        request, response = artifact.get("request"), artifact.get("response")
        series = request.get("series") if isinstance(request, dict) else None
        rows = response.get("forecasts") if isinstance(response, dict) else None
        if not isinstance(series, list) or not isinstance(rows, list) or len(series) != len(rows):
            raise ForecastAdapterError("artifact request and response do not line up series for series")
        labels = ((artifact.get("context") or {}).get("series")) or []
        for i, item in enumerate(series):
            if not isinstance(item, dict) or not isinstance(item.get("values"), list) \
                    or any(isinstance(v, list) for v in item["values"]):
                raise ForecastAdapterError("artifact replay supports univariate series only")
            series_id = labels[i].get("series_id") if i < len(labels) and isinstance(labels[i], dict) else None
            key = _key(series_id, item["values"], item.get("freq"), request.get("horizon"))
            if key in self._index and self._index[key][0].get("artifact_id") != artifact.get("artifact_id"):
                raise ForecastAdapterError("two artifacts cover the same series, history, frequency and horizon; "
                                           "replay refuses to choose between them",
                                           details={"series_id": series_id})
            self._index[key] = (artifact, i)

    def covers(self, request: ForecastRequest) -> bool:
        """Whether a saved artifact holds this exact series, history, frequency and horizon.

        The inference engine withholds provider error text, so callers that want
        to say "this forecast was never bought" should ask here first.
        """
        return _key(request.series_id, request.history, request.frequency, request.horizon) in self._index

    def forecast(self, request: ForecastRequest) -> ForecastResult:
        found = self._index.get(_key(request.series_id, request.history, request.frequency, request.horizon))
        if found is None:
            raise ForecastAdapterError(
                "no saved artifact covers this request (series_id, exact history, frequency and horizon must match); "
                "replay never contacts the service", details={"series_id": request.series_id})
        artifact, i = found
        meta = artifact["response"].get("meta") or {}
        try:
            quantiles = {float(q): values for q, values in artifact["response"]["forecasts"][i]["quantiles"].items()}
            if set(request.quantiles) - set(quantiles) or 0.5 not in quantiles \
                    or any(not isinstance(v, list) or len(v) != request.horizon for v in quantiles.values()):
                raise ValueError("missing or malformed quantiles")
            point = tuple(float(v) for v in quantiles[0.5])
            marginal = tuple({q: float(values[step]) for q, values in quantiles.items()}
                             for step in range(request.horizon))
        except (KeyError, TypeError, ValueError, AttributeError):
            raise ForecastAdapterError("artifact does not hold the requested quantiles",
                                       details={"series_id": request.series_id}) from None
        return ForecastResult(point, marginal, metadata={
            "provider": "ephemeris", "source": "artifact_replay", "point_definition": "median",
            "artifact_id": artifact.get("artifact_id"), "request_sha256": artifact.get("request_sha256"),
            "artifact_created_at": artifact.get("created_at"), "series_index": i,
            "idempotency_key": (artifact.get("transport") or {}).get("idempotency_key"),
            "mode": artifact["request"].get("mode"), "model": artifact["request"].get("model"),
            "models_used": meta.get("models_used"), "billing": meta.get("billing"),
            "alignment_basis": "request_order", "revision_attested": False,
        }, timestamps=request.future_timestamps, series_id=request.series_id, unit=request.unit)

    def register(self, engine, name: str = "ephemeris/replay") -> str:
        engine.register(name, self, capabilities=self.capabilities, revision=self.revision, deterministic=True)
        return name
