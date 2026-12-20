# Gnomon

**Time series analysis, forecasting and backtesting for people and AI agents.**

When a number moves unexpectedly, you need to know what changed, whether
the data is complete and how far off your forecast was. Gnomon brings those
checks together in an open-source Python CLI that runs on your machine.

Use it to investigate a drop in traffic, compare demand forecasts or track
how well a market model performs over time. A read-only Model Context Protocol
(MCP) server lets agents inspect the results you choose to share while raw
records stay local.

[Try the demo](#try-it-locally) · [Connect an AI agent](#connect-an-ai-agent-with-mcp) · [Use your own data](#use-your-own-data) · [Agent instructions](skills/use-gnomon/SKILL.md)

## Try it locally

With Python 3.11–3.13 on macOS or Linux, run the following in a terminal.
The demo uses synthetic data and needs no API key or model download.

```sh
git clone https://github.com/TensorLink-AI/Gnomon.git
cd Gnomon
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
gnomon demo ~/gnomon-shop
gnomon brief ~/gnomon-shop
```

Choose a new directory for the demo. To inspect the published JSON that the server
reads, run `gnomon show ~/gnomon-shop`.

## Use your own data

| What do you want to do? | Start here |
| --- | --- |
| Check daily totals for gaps and compare weeks by service, site or product | [Validate CSV or SQLite data](docs/local.md#connect-your-own-data) |
| Compare forecasting methods on the same historical periods and score new predictions | [Run a rolling backtest](docs/local.md#series-forecasts) |
| Find out how often repeated alerts would interrupt your team | [Test alert grouping in shadow mode](docs/local.md#shadow-mode) |
| Forecast the next 48 hourly market bars using only data available at a chosen cutoff | [Work with timestamped market data](docs/local.md#hourly-market-snapshots) |

## Connect an AI agent with MCP

The weekly MCP server lets an agent inspect a published report, check a
percentage change and retrieve a seven-day forecast. With Docker running
locally, build the reader and generate your client's configuration.

```sh
docker build -t gnomon-reader:2 .
gnomon config ~/gnomon-shop --docker
```

Add the printed server entry to your client's MCP settings. Then ask:

> Check the reported revenue change. Which store should I investigate first,
> and what evidence would I need to confirm the cause?

The Docker reader has no network access and mounts only the published
report directory. **Your AI provider can see everything in the report.**
Review it before connecting, and check whether the agent has other ways
to access your files.

For market data, `gnomon market-serve` exposes a single forecast through a
separate read-only MCP server. The default forecast repeats the last price.
You can also supply a Cascade Market u191 checkpoint. Neither server can
place trades.

## Example report from the demo

> Revenue fell 12% this week. Was it one store or both?

The two-store demo produces this weekly report excerpt.

```text
  AUD 12,320   (-12.00% vs 14,000 in the previous seven days)
  North   -2,100   lower on 7 days, higher on 0 days
  South   +420   lower on 0 days, higher on 7 days
  • segment threshold reached
  • review the overall change or comparison base
  Next seven days   12,320   via weekly_repeat
  Four selection weeks   mean absolute error 420
  Completeness unknown. No independent daily control.
```

North accounted for the entire decline. South's growth offset AUD 420 of it.
North was down on every day of the week compared with the same weekday a week
earlier.

The last line matters. The demo has no independent sales totals to check
against. Before concluding that demand fell, compare North's reported sales
with its register totals to see whether any transactions are missing.

## Development

Install the development tools with `python -m pip install -e '.[dev]'` and run
`pytest -q`. To include the Docker isolation test, build the reader image
above and run `GNOMON_DOCKER=1 pytest -q`.

[Operator guide](docs/local.md) · [Agent instructions](skills/use-gnomon/SKILL.md) · [Apache 2.0 license](LICENSE)
