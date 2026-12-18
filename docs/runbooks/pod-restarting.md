# pod-restarting

**Severity:** sev3 · **Layer:** kubernetes · **Type:** cause alert

An app container has restarted more than twice (crash loop or OOM kill).

## Condition

```
max(k8s_container_restarts{k8s_namespace_name=~"acme-.*|loadgen|batch|observability"})
> 2
```

## Check

1. kubectl get pods -A: which pod, and is it CrashLoopBackOff?
1. kubectl describe pod: Last State reason (OOMKilled = memory limit).
1. Logs: k8s_events stream for BackOff / Killing; was there a rollout just before?

## Fix

- Roll back the deployment (kubectl rollout undo) or raise the memory limit.

Dashboards: http://localhost:5080 (folder default, Acme Insights).
