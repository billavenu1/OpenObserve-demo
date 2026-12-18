# sql-slow

**Severity:** sev3 · **Layer:** database · **Type:** cause alert

At least one SQL statement has a P95 above 250 ms.

## Condition

```
SELECT substr(db_statement, 1, 80) AS statement, approx_percentile_cont(duration, 0.95) / 1000 AS p95_ms FROM "default" WHERE db_system = 'postgresql' GROUP BY statement HAVING approx_percentile_cont(duration, 0.95) / 1000 > 250
>= 1
```

## Check

1. Database: slowest statements, blocks read by source (heap_read = cache misses).
1. Postgres: EXPLAIN the statement; look for a sequential scan.

## Fix

- Add or restore the index; rewrite casts on indexed columns.

Dashboards: http://localhost:5080 (folder default, Acme Insights).
