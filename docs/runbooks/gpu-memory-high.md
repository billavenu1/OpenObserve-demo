# gpu-memory-high

**Severity:** sev3 · **Layer:** compute · **Type:** cause alert

GPU memory is above 90%.

## Condition

```
100 * max(dcgm_fi_dev_fb_used / (dcgm_fi_dev_fb_used + dcgm_fi_dev_fb_free))
> 90
```

## Check

1. Compute: GPU memory, Inference: KV cache.
1. Timeline: what else was scheduled on the node.

## Fix

- Keep other workloads off the GPU; lower --gpu-memory-utilization headroom.

Dashboards: http://localhost:5080 (folder default, Acme Insights).
