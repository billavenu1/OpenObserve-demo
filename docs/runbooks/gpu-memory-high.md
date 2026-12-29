# gpu-memory-high

**Severity:** sev3 · **Layer:** compute · **Type:** cause alert

GPU memory is above 90%.

## Condition

```
100 * max(dcgm_fi_dev_fb_used / (dcgm_fi_dev_fb_used + dcgm_fi_dev_fb_free))
> 90
```

## Check

1. Inference: KV cache. In this lab the simulated GPU memory follows it.
1. Real vLLM reserves most GPU memory at startup: raise this threshold there, or drop the alert.

## Fix

- Keep other workloads off the GPU; lower --gpu-memory-utilization headroom.

Dashboards: http://localhost:5080 (folder default, Acme Insights).
