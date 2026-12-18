# kv-cache-high

**Severity:** sev3 · **Layer:** inference · **Type:** cause alert

KV cache is above 90%: the server will queue or pre-empt.

## Condition

```
max(vllm:kv_cache_usage_perc)
> 0.9
```

## Check

1. Inference: KV cache, waiting requests.
1. Timeline: long-generation batch jobs.

## Fix

- Cap max_tokens for batch traffic; route it to a separate replica.

Dashboards: http://localhost:5080 (folder default, Acme Insights).
