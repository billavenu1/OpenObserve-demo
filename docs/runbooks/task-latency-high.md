# task-latency-high

**Severity:** sev2 · **Layer:** business · **Type:** symptom alert

P95 agent task time is above 6 s.

## Condition

```
histogram_quantile(0.95, sum by (le) (rate(acme_agent_task_duration_bucket[5m])))
> 6
```

## Check

1. Agents: average time per LangGraph node shows which step is slow.
1. Inference: queue time and time to first token.
1. Database: P95 SQL span duration and slowest statements.

## Fix

- Follow the slow node down to its layer and use that layer's runbook.

Dashboards: http://localhost:5080 (folder default, Acme Insights).
