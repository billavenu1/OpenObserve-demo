# db-unreachable

**Severity:** sev1 · **Layer:** database · **Type:** cause alert

The collector cannot open a TCP connection to Postgres: the database is down or unreachable.

## Condition

```
min(max_over_time(tcpcheck_status[1m]))
< 1
```

## Check

1. podman ps -a / kubectl get pods: is postgres running?
1. Database: connections dropped to zero; agents: run_sql errors.

## Fix

- Start postgres; check disk and memory on its node.

Dashboards: http://localhost:5080 (folder default, Acme Insights).
