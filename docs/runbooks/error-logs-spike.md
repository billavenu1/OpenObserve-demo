# error-logs-spike

**Severity:** sev3 · **Layer:** logs · **Type:** cause alert

More than 25 ERROR log lines in 5 minutes.

## Condition

```
SELECT count(*) AS errors FROM "app_logs" WHERE severity = 'ERROR' HAVING count(*) > 25
>= 1
```

## Check

1. Logs: top error messages and the trace_id of recent ones.

## Fix

- Follow the trace_id into the trace to find the failing span.

Dashboards: http://localhost:5080 (folder default, Acme Insights).
