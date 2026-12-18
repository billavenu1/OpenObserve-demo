# llm-call-slow-but-server-fast

**Severity:** sev3 · **Layer:** network · **Type:** cause alert

Agents see LLM calls 0.5 s slower than the LLM server reports: time is lost in the network path.

## Condition

```
histogram_quantile(0.95, sum by (le) (rate(gen_ai_client_operation_duration_bucket[5m]))) - histogram_quantile(0.95, sum by (le) (rate(vllm:e2e_request_latency_seconds_bucket[5m])))
> 0.5
```

## Check

1. Agents: P95 LLM call duration vs Inference: end-to-end latency.
1. Compute: host network errors and drops.
1. llm-gw: acme_netem_delay_ms.

## Fix

- Check the proxy / mesh / DNS between agents and the LLM service.

Dashboards: http://localhost:5080 (folder default, Acme Insights).
