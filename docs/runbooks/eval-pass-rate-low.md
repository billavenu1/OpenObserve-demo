# eval-pass-rate-low

**Severity:** sev3 · **Layer:** quality · **Type:** symptom alert

The golden-set eval pass rate dropped below 75% for an agent.

## Condition

```
min(acme_eval_pass_rate)
< 75
```

## Check

1. Overview / Agents: which agent fails the golden set.
1. Logs: eval-job lines show per-agent pass rates.

## Fix

- Compare prompts and routing with the last good version; roll back.

Dashboards: http://localhost:5080 (folder default, Acme Insights).
