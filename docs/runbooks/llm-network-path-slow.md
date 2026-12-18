# llm-network-path-slow

**Severity:** sev3 · **Layer:** network · **Type:** cause alert

The same health check is 200 ms slower through the agents' network path (llm-gw) than direct: time is lost between the agents and the LLM server, not in it.

## Condition

```
max(httpcheck_duration{http_url=~"http://llm-gw[.:].*"}) - max(httpcheck_duration{http_url=~"http://llm-sim[.:].*"})
> 200
```

## Check

1. Inference: agent-side vs server-side LLM latency (a gap = network).
1. Overview: synthetic probe latency per URL.
1. Compute: host network errors and drops.
1. Inference: injected delay on llm-gw.

## Fix

- Check the proxy / mesh / DNS between agents and the LLM service; bypass it if needed.

Dashboards: http://localhost:5080 (folder default, Acme Insights).
