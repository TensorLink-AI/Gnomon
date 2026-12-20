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
# control = "finance.sqlite"
```

Use short aliases starting with a letter and containing only ASCII letters, digits,
underscores or hyphens. Use 1–100 disjoint segments. Pick a positive alert threshold
in percent. Keep source files outside the reserved `public/` and `history/` folders.
Use trusted, operator-owned paths, directories and databases.

Supply exactly one row per segment per UTC day for the last 56 completed days.
Older dates are ignored. Exclude today's partial records. Include an explicit zero
when the business confirms zero activity. Example rows follow.

```csv
day,segment,amount
2026-01-01,North,1250.25
2026-01-01,South,980
```

Use ISO dates and finite plain numbers with up to four fractional digits and
absolute values up to one trillion. For a `.sqlite` file the fixed read-only query
is `SELECT day, segment, amount FROM daily`. Define the table or view yourself.
Use decimal text or scaled integers for exact monetary amounts. No SQL comes from
the agent. Prepare complete snapshots before refresh.

Optional `control` points to another CSV or SQLite extract with the same columns
and one segment named `total`. Each day's sum must match exactly. Use an independent
source such as accounting close records. Matching cannot detect a shared upstream
omission. Without this file Gnomon checks coverage and arithmetic only.

## Operate and investigate

Run one publisher at a time with `gnomon refresh /absolute/project` after
each UTC close. Pipe output to a protected local log or discard it. Monitor the
exit code in your scheduler. Use `gnomon brief /absolute/project` for people
and `gnomon show /absolute/project` for the current JSON report.

| Refresh exit | Response |
| --- | --- |
| 0 | All metrics ready, within thresholds |
| 1 | Review a large change or a nonpositive comparison base |
| 2 | Investigate a withheld metric, invalid configuration or publication error |

A refresh withdraws the prior snapshot before reading configuration. The brief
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
to four decimals. Checks use a tolerance of 0.01 percentage point. Contributions
are changes in the metric's units. They describe an accounting identity.

For the next seven-day total Gnomon compares repeating the prior week with the
expanding daily mean. Four successive weeks are predicted using preceding days
only. Lowest mean absolute weekly error wins, with ties going to weekly repeat.
These selection errors use the latest snapshot. Revised data can distort them.
No independent forecast test or calibrated interval is implied.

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
