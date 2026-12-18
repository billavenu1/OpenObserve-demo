# ttft-high

**Severity:** sev3 · **Layer:** inference · **Type:** cause alert

P95 time to first token is above 2 s.

## Condition

```
histogram_quantile(0.95, sum by (le) (rate(vllm:time_to_first_token_seconds_bucket[5m])))
> 2
```

## Check

1. Inference: queue time vs prefill time.
1. Compute: GPU memory and utilisation.

## Fix

- Same as llm-queue-backlog.

Dashboards: http://localhost:5080 (folder default, Acme Insights).
