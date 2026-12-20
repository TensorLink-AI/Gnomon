---
name: use-gnomon
description: Use when a user asks about business metrics, weekly changes, checks or forecasts through Gnomon.
---

Start each question with `gnomon_metrics`. Pass its receipt as `expected_receipt`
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
