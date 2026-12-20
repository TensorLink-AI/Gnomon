# Gnomon

**Check business metrics, backtest forecasts and share selected results with an AI assistant.**

Gnomon 2.0.0a6 runs locally with Python 3.11–3.13. The core uses only the
standard library. No account or external inference is required.

| Goal | Commands | Guide |
| --- | --- | --- |
| Explain changes in weekly totals | `check`, `refresh`, `brief`, `review` | [Business data](docs/local.md#connect-your-own-data) |
| Measure repeated alerts without suppressing them | `refresh --shadow`, `shadow` | [Shadow mode](docs/local.md#shadow-mode) |
| Compare point forecasts on a regular CSV series | `forecast`, `score` | [Series forecasts](docs/local.md#series-forecasts) |
| Forecast from timestamped hourly observations | `market`, `market-score`, `market-serve` | [Market snapshots](docs/local.md#hourly-market-snapshots) |

## Example briefing

> “Revenue fell 12%. Which stores account for it, and can we trust the figure?”

In the synthetic shop, weekly revenue fell from AUD 14,000 to AUD 12,320.
North lost AUD 2,100 and South gained AUD 420. The arithmetic checks out.
The shop hasn't supplied independent finance totals, so the next step is to
reconcile North's receipts before concluding demand fell.

## Try it locally

Use a fresh Python 3.11–3.13 virtual environment in this checkout.

```sh
python -m pip install .
gnomon demo ~/gnomon-shop
gnomon brief ~/gnomon-shop
gnomon show ~/gnomon-shop
```

The demo creates a
new directory and refuses to overwrite an existing one.

## Connect an assistant

From the checkout on a Unix host with a local Docker engine, run

```sh
docker build -t gnomon-reader:2 .
gnomon config ~/gnomon-shop --docker
```

Merge the printed server entry into your stdio MCP client. The reader gets
one read-only publication directory and no network. The operator keeps the
database, private history and configuration. **Your assistant provider can see
the approved summaries.** Review them first and restrict other agent tools.

| Question | Read-only tool |
| --- | --- |
| What needs attention? | `gnomon_metrics` |
| Which segments account for the movement? | `gnomon_investigate` |
| Is the percentage change correct? | `gnomon_check_change` |
| What could next week look like? | `gnomon_outlook` |

## Forecast a series locally

Use `gnomon forecast` for a regular series such as hourly closing prices.
It includes rolling backtests. Save the forecasts and use `gnomon score`
when actuals arrive. [CSV example and external model format](docs/local.md#series-forecasts).
No ep installation, credentials or model downloads required.

## Forecast hourly markets

`gnomon market` selects the latest available revision of each closed bar at a
specified cutoff. It produces a forecast for the next 48 hourly bars using last value or an
optional, separately supplied Cascade Market u191 checkpoint. No weights are
included. [Prepare the CSV and score a forecast](docs/local.md#hourly-market-snapshots).

The separate `gnomon market-serve` stdio server exposes one receipt-pinned
forecast through `gnomon_market_forecast`. The assistant sees the full
snapshot. Neither server can execute orders.

## Operate

Set up [your own daily CSV or SQLite extract](docs/local.md). Run
`gnomon check /path/to/project` to validate inputs privately. Schedule
`gnomon refresh /path/to/project` after close. It compares two seven-day
windows, checks independent daily totals when provided, and scores two local
forecast baselines on four historical weeks. Invalid inputs withhold the
affected metric. Receipts link answers to local snapshots. Reports expire
at UTC midnight. A comparison needs 14 complete days. An outlook needs 56.
Seven days after issuing a forecast, use `gnomon review /path/to/project RECEIPT`
to compare the archived candidates with the matching week's actual total.

To assess repeated alerts, run `gnomon refresh /path/to/project --shadow` and
`gnomon shadow /path/to/project`. [Compare interruptions privately](docs/local.md#shadow-mode)
before changing any notification rules. All existing checks and exit codes still apply.

[Operator guide](docs/local.md) · [Agent instructions](skills/use-gnomon/SKILL.md) · [License](LICENSE)

## Development

For development install `python -m pip install -e '.[dev]'` and run
`pytest -q`. After building the image run `GNOMON_DOCKER=1 pytest -q`.
