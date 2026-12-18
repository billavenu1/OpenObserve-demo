# sql-errors

**Severity:** sev3 · **Layer:** database · **Type:** cause alert

Agent-generated SQL is failing (more than 1 per minute).

## Condition

```
60 * sum(rate(acme_sql_errors[5m]))
> 1
```

## Check

1. Database: SQL errors by kind (syntax = prompt/model, timeout = slow query).
1. Timeline: was agent-service deployed just before?

## Fix

- syntax: roll back the prompt change.
- timeout: see sql-slow.

Dashboards: http://localhost:5080 (folder default, Acme Insights).
