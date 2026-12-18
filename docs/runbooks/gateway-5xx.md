# gateway-5xx

**Severity:** sev2 · **Layer:** api · **Type:** symptom alert

Gateway returns 5xx to users.

## Condition

```
sum(rate(http_server_duration_count{service_name="gateway",http_status_code=~"5.."}[5m]))
> 0.05
```

## Check

1. Overview: gateway requests by status code (502 = agent failed, 503 = agent unreachable).
1. Traces: recent failed agent runs and their status message.

## Fix

- 503: restart or scale agent-service.
- 502: follow the failing dependency (LLM or DB).

Dashboards: http://localhost:5080 (folder default, Acme Insights).
