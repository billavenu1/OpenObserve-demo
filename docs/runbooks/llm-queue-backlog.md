# llm-queue-backlog

**Severity:** sev3 · **Layer:** inference · **Type:** cause alert

Requests are queueing in the LLM server.

## Condition

```
sum(vllm:num_requests_waiting)
> 4
```

## Check

1. Inference: waiting vs running, KV cache usage.
1. Timeline: did a batch job (reindex) start sending requests to the same server?
1. Ignore GPU memory here: real vLLM reserves most of it at startup, so it is always near full.

## Fix

- Give batch traffic its own model server replica, or cap its concurrency and max_tokens.
- Scale out on queue depth (KEDA on vllm:num_requests_waiting).
- Tune --max-num-seqs / --gpu-memory-utilization.

Dashboards: http://localhost:5080 (folder default, Acme Insights).
