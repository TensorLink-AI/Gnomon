# Gnomon

<!-- mcp-name: io.github.TensorLink-AI/gnomon -->

**Give your AI assistant a weekly business briefing while keeping the underlying records on your own infrastructure.**

> “Revenue fell 12%. Which stores account for the change? Can I trust the figure?”

In the included example, revenue falls from AUD 14,000 to 12,320. North accounts for a
2,100 decline and South offsets 420. Gnomon verifies the percentage and reports whether
the figures agree with independent daily totals. The figures alone cannot tell you
whether customers bought less or a store stopped reporting transactions.

## Quick start

Use Python 3.11–3.13 and a virtual environment. Install this checkout for the local pilot.
No model account, API key or runtime dependency is required.

```bash
python -m pip install .
gnomon local demo ~/gnomon-shop
gnomon local brief ~/gnomon-shop
gnomon local config ~/gnomon-shop
```

The last command prints settings for a local stdio MCP client. Merge the
`gnomon-business` entry into the client's server configuration. Use the synthetic
shop first. For business data follow the [isolated setup and data contract](docs/local.md).

| Ask your assistant | Tool |
| --- | --- |
| Which approved metrics need attention? | `gnomon_metrics` |
| What changed across the last two complete seven-day windows? | `gnomon_investigate` |
| Is the reported percentage correct? | `gnomon_check_change` |
| What is the next week's estimate and how large were historical errors? | `gnomon_outlook` |

**You control the disclosure.** The operator reads local CSV exports or SQLite views,
runs checks, and publishes a summary locally. The four tools read only that publication.
The optional Docker reader has networking disabled and mounts only the summary directory.
Your AI host and its model provider can still receive the summaries. Review what you
publish and restrict the host's other tools.

## Run it daily

1. Define each approved metric, unit, expected segments and alert threshold in
   `business.toml`. Segment breakdowns can stay private.
2. Schedule `gnomon local refresh ~/gnomon-shop` after your daily close.
   Missing days, duplicate rows and failed reconciliations withhold affected metrics.
3. Use the exit code to route exceptions to a person. Every published report has a
   local history copy, receipt and expiry. No continuous model calls are required.

[Operator guide](docs/local.md) · [Assistant instructions](skills/use-gnomon/SKILL.md) · [All guides](docs/README.md)

## Developer toolkit

The separate general-purpose runtime remains available for teams building custom
models, backtests and outcome tracking. The released `gnomon-forecast==1.4.0`
installation is separate from this checkout's pilot.

`gnomon mcp serve` enables the developer interface. The agent gets 6 tools by default
(`gnomon_inspect`, `gnomon_describe`, `gnomon_capabilities`, `gnomon_forecast`,
`gnomon_evaluate`, `gnomon_read`). Its data and provider permissions are broader.
Keep it separate from a restricted business connection.

```python
from gnomon import ForecastRequest, ForecastResult, InferenceEngine

def my_forecaster(request):
    return ForecastResult((request.history[-1],) * request.horizon)

engine = InferenceEngine()
engine.register("my-model", my_forecaster)
execution = engine.forecast("my-model", ForecastRequest((10, 12, 11), 2))
print(execution.result.point)
```

[Python](docs/python-api.md) · [CLI](docs/cli-reference.md) · [Developer MCP](integrations/mcp/README.md) · [Outcome ledger](docs/production/OPERATIONS.md)

## Optional connectors

Ephemeris and other remote providers require separate configuration in the developer
runtime. The local briefing ignores those connections. Customer pilots and measured
productivity gains remain pending.

[Changelog](CHANGELOG.md) · [License](LICENSE) · A gnomon casts the shadow on a sundial.
