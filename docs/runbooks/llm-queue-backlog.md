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
1. Timeline: did a batch job (reindex) start on the inference node?
1. Compute: GPU memory near full while utilisation is not at 100% = out of room, not speed.

## Fix

- Move batch jobs off inference nodes (taints / affinity).
- Scale out on queue depth (KEDA on vllm:num_requests_waiting).
- Tune --max-num-seqs / --gpu-memory-utilization.

Dashboards: http://localhost:5080 (folder default, Acme Insights).
