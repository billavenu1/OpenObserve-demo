# probe-failing

**Severity:** sev2 · **Layer:** network · **Type:** cause alert

A synthetic health probe has not returned 2xx for 2 minutes.

## Condition

```
min(max_over_time(httpcheck_status{http_status_class="2xx"}[2m]))
< 1
```

## Check

1. Overview: probe up by URL.
1. podman ps / kubectl get pods for that service.

## Fix

- Restart the failing service; check its logs for the crash reason.

Dashboards: http://localhost:5080 (folder default, Acme Insights).
