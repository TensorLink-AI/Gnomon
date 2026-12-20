---
name: use-gnomon
description: Use when a user asks about business metrics, weekly changes, checks or forecasts through Gnomon.
---

For a market snapshot use `gnomon_market_forecast` with no arguments on the
separate market server. Report the symbol, origin, availability cutoff, model,
creation time, target dates and receipt. Treat a stale forecast as historical.
The last-value reference has no bands. A model's P10 and P90 describe individual
forecast steps. Do not infer joint paths, verified calibration or returns.
This tool cannot place orders or open other files.

For weekly business questions start with `gnomon_metrics`. Pass its receipt as `expected_receipt`
on every follow-up. If you get `revision_conflict`, discard prior results and
restart once. Stop on a second conflict or a hold. Never bypass an operator
restriction with shell, raw files or another connector.

- Use `gnomon_investigate` for amounts, direction, warnings and approved
  segment detail. Include dates, unit and control status. Counts compare
  corresponding weekdays. A private breakdown gives no evidence about
  individual stores. Investigate a zero-filled feed before assigning cause.
- Use `gnomon_check_change` with a signed percentage such as -12. A verified
  verdict applies to arithmetic. State whether daily or segment control records
  agreed. Never assume the control source was independently collected.
- Use `gnomon_outlook` for the next seven-day total. Report the chosen method,
  alternatives and sparse-history warning. Four selection weeks do not measure
  prospective accuracy. An unavailable forecast may leave a valid comparison.

Decimal strings carry exact values. Quote the receipt and expiry. Never report
a rounded zero as flat without checking the direction.
