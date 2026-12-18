# task-success-low

**Severity:** sev2 · **Layer:** business · **Type:** symptom alert

Fewer than 80% of agent tasks succeed.

## Condition

```
100 * sum(rate(acme_agent_tasks{status="success"}[5m])) / sum(rate(acme_agent_tasks[5m]))
< 80
```

## Check

1. Overview: which agent and which status (error or handoff) is growing.
1. Agents: tool calls by status, LLM calls per task (looping?).
1. Logs: top error messages for agent-service.

## Fix

- Roll back the last agent-service deploy if errors started with it.
- If handoffs: check RAG retrieval score and the docs table.

Dashboards: http://localhost:5080 (folder default, Acme Insights).
