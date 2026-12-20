# Gnomon

**Local time-series analysis for AI agents.**

A missing sales report can look like a drop in demand. Gnomon checks that
the expected records are there, shows which stores account for the change
and flags gaps in the evidence. With a scheduled refresh, your agent can show you what
needs a closer look each week before you change staffing or stock orders.

Run Gnomon locally to check business metrics and test forecasts against actual
outcomes. Through the Model Context Protocol (MCP), your agent can read the
summaries you choose to share while individual records stay in your database.

## How an agent investigates a revenue drop

> Revenue fell 12% this week. Was it one store or both?

Here's part of the weekly report from Gnomon's two-store demo.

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

## Connect your agent

With Docker running locally, build the read-only server and generate the
configuration for your MCP client.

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

## Use your own data

- **[Weekly business reports](docs/local.md#connect-your-own-data)** — Start with
  daily amounts in CSV or SQLite. Compare two weeks with 14 complete days of
  data, or add a seven-day forecast with 56 days. [Shadow mode](docs/local.md#shadow-mode)
  shows which repeated alerts could be grouped while keeping every warning.
- **[Forecasts and backtests](docs/local.md#series-forecasts)** — Run
  `gnomon forecast` on a regularly spaced series. Save the predictions and run
  `gnomon score` when the actual values arrive.
- **[Hourly market data](docs/local.md#hourly-market-snapshots)** — Use
  `gnomon market` to forecast the next 48 hourly bars from the information
  available at a chosen time. Use the last observed price or supply a Cascade
  Market u191 checkpoint. A separate read-only MCP server can share one
  forecast. Gnomon cannot place trades.

## Development

Install the development tools with `python -m pip install -e '.[dev]'` and run
`pytest -q`. To include the Docker isolation test, build the reader image
above and run `GNOMON_DOCKER=1 pytest -q`.

[Operator guide](docs/local.md) · [Agent instructions](skills/use-gnomon/SKILL.md) · [Apache 2.0 license](LICENSE)
