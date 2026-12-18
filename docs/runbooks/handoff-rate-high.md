# handoff-rate-high

**Severity:** sev3 · **Layer:** business · **Type:** symptom alert

More than 20% of tasks are handed to a human.

## Condition

```
100 * sum(rate(acme_agent_handoffs[10m])) / sum(rate(acme_agent_tasks[10m]))
> 20
```

## Check

1. Overview: handoffs by reason (no_relevant_docs, sql_failed).

## Fix

- no_relevant_docs: refresh the docs index.
- sql_failed: see the sql-errors runbook.

Dashboards: http://localhost:5080 (folder default, Acme Insights).
