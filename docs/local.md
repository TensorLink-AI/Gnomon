# Run a private weekly briefing

Use this pilot for additive daily measures such as revenue, returns or orders.
Rates, unique customers, balances and overlapping groups need different aggregation.
The business owns the extract, definitions, publication directory and access policy.

## Test the connection

From a clean checkout and an activated Python 3.11–3.13 virtual environment, run
`python -m pip install .`. Create a synthetic project outside your repository.

```bash
gnomon demo ~/gnomon-shop
gnomon brief ~/gnomon-shop
gnomon show ~/gnomon-shop
docker build --network none -t gnomon-reader:2 .
gnomon config ~/gnomon-shop --docker
```

The build needs a local Python 3.12 slim image or permission to fetch it. Use a
local Docker engine on Unix. The generated stdio command disables runtime networking,
drops capabilities, disables image pulls and mounts only the publication directory
read-only. The reader follows atomic file replacements there. Review the generated
configuration before merging it into the client's MCP settings. A host that uses
another format needs the same command and argument array.

Without Docker, omit `--docker` to use the installed interpreter. That process
inherits your operating system permissions. Use a dedicated account and virtual
environment. Never give an untrusted assistant shell, Docker socket, filesystem or
other connector access to the publisher. Use separate projects and operating system
access controls per audience. Anyone with access to the reader can see **every**
published metric. The stdio reader has no user login or role management.

Ask “Which metrics need attention? Verify the percentage change, explain each
store's contribution, and distinguish observations from forecasts.” Expect a
12% decline. Try a claim of +12% and expect an incorrect verdict. The demo has
no independent control file. The arithmetic can be correct even when the source
is wrong.

## Connect your own data

Use a new private project directory, separate from the demo. Create
`business.toml` and add one table per published alias.

```toml
[revenue]
source = "sales.csv"
unit = "AUD"
segments = ["North", "South"]
publish_segments = false
alert_pct = 10
# segment_alert_pct = 15
# control = "finance.sqlite"
# require_control = true
# segment_control = "store-close.csv"
# require_unit = true
# min_active_days = 2
# min_contributors = 5
```

Use short aliases starting with a letter and containing only ASCII letters, digits,
underscores or hyphens. Use 1–100 disjoint segments. Pick a positive alert threshold
in percent. Keep source files outside the reserved `public/` and `history/` folders.
Use trusted, operator-owned paths, directories and databases.

Supply one row per segment per UTC day. Comparisons require the last 14 completed days. Forecasts require 56.
Older dates are ignored. Exclude today's partial records. Include an explicit zero
when the business confirms zero activity. Example rows follow.

```csv
day,segment,amount
2026-01-01,North,1250.25
2026-01-01,South,980
```

Use ISO dates and finite decimal amounts with at most four fractional places
and absolute values up to one trillion. Whitespace, .50 and 1e3 are accepted.
The operator reads the daily table or view of a .sqlite database in read-only
mode using the same columns as CSV. Use a trusted export with days already
aligned to UTC. A local trading day may span two UTC dates.
Use decimal text or scaled integers for exact monetary amounts. No SQL comes from
the agent. Prepare complete snapshots before refresh.

Optional `control` points to another CSV or SQLite extract with the same columns
and one segment named `total`. Each day's sum must match exactly. Use an independent
source such as accounting close records. Matching cannot detect a shared upstream
omission. Without this file Gnomon checks coverage and arithmetic only.

Set `require_control=true` to block a missing daily control. Use
`segment_control` with the same segment aliases as the source to catch offsetting
allocation errors. It must cover the same dates. Distinct files can still share
upstream mistakes. Use both controls if both assurances are required.

The optional `unit` column must match the configured unit. Use `require_unit=true`
to require it on all sources and controls. The publisher remembers units in
`.units.json`. Use a new metric alias for a new unit or definition. The first
publication without source labels relies on the operator's declaration.

Set `min_contributors` to require an upstream integer `contributors` count per
segment-day on the primary source. A missing or low count withholds the entire
metric. Set `min_active_days` to require that many nonzero days per segment in
each comparison week. Neither rule guarantees anonymity or detects every omission.
Review overlapping releases and small groups before enabling the assistant.

Published segments inherit the aggregate alert threshold. Use
`segment_alert_pct` for an independent threshold, including anonymous warnings
when `publish_segments=false`. A fully inactive segment raises a warning even
when no threshold was configured. Without segment reconciliation, a matching
percentage then yields insufficient evidence and the forecast is withheld.
Inactive warnings can themselves reveal information. Published counts of higher
and lower days compare corresponding weekdays within the two weeks.

## Upgrade safely

1. Stop old readers and schedulers. Back up private history, inputs and
   configuration. Keep projects outside the checkout. Use new virtual environments.
2. Run `gnomon check PROJECT`. This validates current inputs without publishing
   or withdrawing anything. Confirm aliases, units, privacy thresholds and control
   provenance with the operator. It cannot test deployment permissions.
3. Rebuild the image and run `gnomon refresh PROJECT`. Inspect `gnomon show PROJECT`
   before regenerating the host configuration. Format 2 rejects old snapshots.
   Whole amounts use integers. Fractional amounts and percentages use strings.
   The `gnomon-forecast` executable is an alias for the new CLI.
4. Check host logs and access policies. On Unix the launcher uses the current
   nonroot UID. For a root publisher it runs as 65534 with group 0 and grants
   that group read access to the publication. Prefer a dedicated nonroot account.
   Keep the project on one trusted local filesystem with advisory locking.

## Operate and investigate

The publisher serializes refreshes with a project lock. Run `gnomon refresh /absolute/project` after
each UTC close. Pipe output to a protected local log or discard it. Monitor the
exit code in your scheduler. Use `gnomon brief /absolute/project` for people
and `gnomon show /absolute/project` for the current JSON report.

| Refresh exit | Response |
| --- | --- |
| 0 | All metrics ready, within thresholds |
| 1 | Review a large change or a nonpositive comparison base |
| 2 | Investigate a withheld metric, invalid configuration or publication error |

A refresh replaces the old publication with a hold before evaluating history
and configuration. A failed withdrawal, inaccessible filesystem or replaced
mount requires disconnecting the reader. Never swap a mounted directory.
A refresh spanning UTC midnight needs a retry. The brief
expires at the next UTC midnight even if the job stops running. If the writer
cannot replace the old file, stop the reader immediately until permissions are
fixed. On a hold, reconcile source coverage, correct the extract, then refresh.
For urgent revocation disconnect the host first. Prior host copies may persist.

Each publication has a SHA-256 receipt over the sorted JSON payload excluding
the receipt itself. Compare it with the local `history/<receipt>.json` copy.
This detects accidental edits. A writer with filesystem access can rewrite both.
Apply retention limits and keep original input vintages privately for replay.

## Interpret the evidence

The signed change uses the preceding seven days as denominator. It is undefined
for a nonpositive base. Thresholds apply to absolute percentage changes rounded
to four decimals using decimal half-even. The verifier recomputes the change
from the original totals. It requires matching direction and a tolerance of
0.01 percentage point against the unrounded value. A verified verdict only
concerns the calculation. Contributions
are changes in the metric's units. They describe an accounting identity.

For the next seven-day total Gnomon compares repeating the prior week with the
expanding daily mean. Four successive weeks are predicted using preceding days
only. Lowest mean absolute weekly error wins, with ties going to weekly repeat.
These selection errors use the latest snapshot. Revised data can distort them.
No independent forecast test or calibrated interval is implied. Fewer than
four nonzero historical weekly totals trigger a sparse-history warning.

Keep the issued receipt. Exactly seven closes later, after the refresh, run
`gnomon review PROJECT RECEIPT` locally. It compares both archived candidates
against that week's observed total, reports absolute errors and both receipts,
and skips unavailable or mismatched aliases and units. Confirm the same business
definition and segment coverage. Forecasts are published during the first target
day. Revisions can change the comparison. The reader cannot access the archive.

Start with `gnomon_metrics` and pin `expected_receipt` on every follow-up.
Restart the whole question on `revision_conflict`. Unpinned checks and outlooks
also guard against a stale preceding investigation until rediscovery.

All summary fields, dates, aliases, breakdowns when enabled, receipt and diagnostics
can reach the assistant provider. Aggregates can reveal sensitive facts through small
groups or differencing across refreshes. Review `public/latest.json` before connecting.
Keep source paths, customer names, notes, credentials and unrelated files out of
the mount. Use a local model if even summaries must stay offline.

## Publication boundary

Reserve the entire public directory for `latest.json`. Symlinked directories
and extra files cause refusal. Never write a source to that directory, even
temporarily. The Docker mount exposes its contents to the container. Use
trusted local storage and a single publisher. Atomic replacement requires the
project and publication directory to share a filesystem.

For a directly supervised reader run `gnomon serve /absolute/project/public/latest.json`.
The CLI also accepts the pilot's optional `local` prefix. Recreate old Docker
settings using `gnomon config /absolute/project --docker`.

## Shadow mode

Run once after each daily close. Keep your normal alert handling in place.
No messages are sent or suppressed. The refresh JSON, MCP responses, holds
and exit codes stay the same. Exit 1 still means review and 2 still needs action.

```bash
gnomon refresh ~/shop --shadow
gnomon shadow ~/shop
gnomon shadow ~/shop --label RECEIPT revenue action
```

Use the receipt printed by the second command and a metric name. Choose
`action`, `ongoing`, `recovered`, `irrelevant` or `missed`. Review quiet days too.
For a lower interruption count to be useful, check every `action` or `missed`
in the review-only group. Feedback never changes the policy automatically.

- **Critical** always proposes interruption for a held metric, inactive segment,
  undefined change baseline or breached weekly boundary. A failed publication
  has no new trial. Follow the existing disconnect instructions immediately.
- **Investigate** proposes one interruption per metric for a new change,
  direction reversal, worsening by at least 10 percentage points since the
  last proposed interruption for that driver, or a seven-day reminder.
  Totals and segments have separate clocks. A gap resets them.
- **Informational** keeps continuing signals, cleared changes and quiet days
  in review. Cleared means the threshold no longer fires. Check the cause
  before concluding that business performance recovered.

Optionally create a separate private `shadow.toml` beside `business.toml`.
For a revenue metric, the following example always surfaces declines that
trigger the existing total warning. It also flags weekly totals outside
illustrative business limits in the metric's units, even on a quiet day.
Omit any setting that does not apply. A cost metric may need different limits.

```toml
[revenue]
always_interrupt_declines = true
min_total = 10000
max_total = 50000
```

Keep the project private. Only mount `public/` for the reader. The local
`.gnomon/shadow.sqlite3` journal retains proposals, driver fingerprints,
percentages and operator labels. Treat these as sensitive. History counts
metric-days, using only the last shadow refresh per UTC close. Revisions
retain prior labels but require fresh review. Compare stable settings in
a separate project per trial. A stale or unmatched receipt gives
`no_current_comparison`. If shadow recording fails, check stderr and retain
all alerts. The preview is never an authority to dismiss a signal.

## Series forecasts

Use one gap-free series per CSV. The default columns are `time,value`.
Supply dates (UTC midnight) or timestamps with an explicit offset. Rows must
be ordered at a constant UTC interval. Use completed observations available
at each origin. Session gaps, revised history and delayed releases need
upstream handling. Never fill closed sessions to force a match.

```bash
gnomon forecast closes.csv --series BTCUSD --unit USD --target close \
  --horizon 2 --season 24 --out next.json
gnomon score next.json --series BTCUSD --unit USD --actuals observed.csv
```

Here closes.csv has columns `time,close` with hourly values. The season is
24 observations. The three default backtest folds each predict two points
from strictly earlier history. Supply at least 54 rows for this example
(folds × horizon plus the larger of eight or twice the season). Change `--folds`
or omit `--season` to skip the seasonal candidate. The alternatives are
the last observed value and the trailing seven-observation median.
The report compares mean absolute errors in the input unit per point.
Use `review` for published weekly totals.

The actuals file needs the same time and target headers and exactly the
two future times. Optional `series` and `unit` columns in either input are
checked against the CLI. Without them, the operator asserts identity.
Store the new JSON privately before outcomes arrive. Its checksum detects
accidental changes. It cannot attest to issuance time or prevent rewriting.

For one independently generated point forecast, add `--external model.csv`
at forecast time. Example with illustrative values for a history ending
at 00:00 UTC, using an example model label.

```csv
model,series,unit,origin,time,prediction
example-v1,BTCUSD,USD,2026-01-01T00:00Z,2026-01-01T01:00Z,95000
example-v1,BTCUSD,USD,2026-01-01T00:00Z,2026-01-01T02:00Z,95100
```

For Cascade Market, export one point per target (e.g. the median close)
and use a revision-specific model label. Gnomon checks dates and identity
and scores these alongside the local forecasts on the new batch only.
It cannot verify the model's training cutoff or run the checkpoint.
No raw file tools are exposed over MCP.

Adapted from Apache-2.0 TensorLink-AI/ep revision 5e8856d. The rolling
comparison replaces ep's forecast check. Prediction and scoring use
Gnomon's own receipts. Old ep prediction files remain readable with ep.

Alpha 5 restores ep's minimum backtest history for new forecasts. Previously
issued alpha 4 batches can still be scored. Timestamps accept UTC dates or
offset times with minute or second precision and up to six fractional second
digits. Numeric observations may have up to ten decimal places. MAE pools
absolute errors before rounding. The score includes an `actuals_hash` to
distinguish revisions of the observed values. This and the forecast receipt
are local consistency checks. Neither establishes when the inputs were available.
Keep stdout private as well as the saved file.

## Hourly market snapshots

Use a private CSV with exactly `symbol,time,available_at,close`. Time is
the **exclusive end** of the completed hourly bar. Use UTC offsets. Supply
each revision as a separate row with its actual first availability to you.
Gnomon selects the last available version at the requested cutoff and rejects
duplicates, gaps and releases before close. At least 48 completed bars are
required. The last 2,048 are used. For session markets pass `--calendar FILE`
with ordered ISO close times, one per line, covering the entire input through
48 future closes. Supply the venue's holiday and session schedule as known
at origin. Only full hourly bars are supported. The default is continuous UTC.

```bash
gnomon market bars.csv --symbol BTC --as-of 2026-12-20T00:00Z --out btc.json
gnomon market-serve btc.json --pin RECEIPT
gnomon market-score btc.json --pin RECEIPT --actuals later.csv --as-of 2026-12-22T01:00Z
```

The first command uses last value. Add `--checkpoint /data/cascade-market/u191`
to use the local frozen model on CPU with Timestral 1.0.0, PyTorch, NumPy
and IANA zone data in the operator environment. Pinned weights, metadata
and config must be present. Known session flags use MarketCast's US Eastern
weekend, rollover and regular-hours convention at bar starts. Output is
48 pointwise hourly medians and 10th/90th percentiles, not joint paths.
Model inference rejects origins through 2026-10-09 00:00 UTC. This checks
the stated study cutoff, not possible pretraining contamination.

Keep the printed receipt independently before revealing outcomes. The
market MCP server is a separate stdio command for one approved forecast,
with no path arguments on the tool and no trading access. Do not mount raw
market files into the weekly reader. Scores report MAE, a last-close reference,
observed band coverage and whether local creation preceded the first target.
Neither a local clock nor a checksum proves issuance time. For prospective
claims have a separate trusted system record the pin and time before outcomes.
The source owner must attest availability and venue identity. For ordinary
series use `gnomon score ... --pin RECEIPT` to check an independently held pin.
