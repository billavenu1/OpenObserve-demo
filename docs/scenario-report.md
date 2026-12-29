# Scenario report (Kubernetes lab, 2026-12-18)

Produced by `python scripts/run_scenarios.py` on the kind cluster, one scenario at a time:
3 minutes with the fault on (4 for oom-kill), then 4 minutes to recover. *Baseline* is the
last value before the fault; *during* is the worst value while it ran. Signals that did not
move are left out. Time to detect is measured from the moment the fault started.

GPU values are simulated (the DCGM exporter derives them from the LLM server's load). Task and
LLM-call P95 values are estimates: they come from OpenTelemetry's default histogram buckets
(0, 5, 10, 25, 50 s and up).

## noisy-neighbour

| Layer | Signal | Baseline | During |
|---|---|---|---|
| Business | Task P95 | 4.83 s | 44.27 s |
| Quality | Eval pass rate (worst agent) | 75 % | 0 % |
| Agent | Handoffs | 11.86 % of tasks | 19.78 % of tasks |
| Agent | Agent-side LLM call P95 | 4.75 s | 18.44 s |
| Inference | Requests waiting | 0 | 44 |
| Inference | KV cache used | 0 % | 91.67 % |
| Inference | Server-side TTFT P95 | 0.48 s | 13.56 s |
| Network | Probe through llm-gw minus direct | 0 ms | 4 ms |
| Compute (GPU, simulated) | GPU utilisation | 3.85 % | 100 % |
| Compute (GPU, simulated) | GPU memory used | 15.53 % | 90.3 % |
| Database | SQL span P95 (traces) | 128 ms | 49.49 ms |
| Logs | ERROR log lines | 3 | 8 |
| Traces | Error spans | 18 | 28 |

| Incident | Alert | Layer | Time to detect |
|---|---|---|---|
| INC-0012 | llm-queue-backlog | inference | 35.6 s |
| INC-0013 | ttft-high | inference | 35.7 s |
| INC-0014 | task-latency-high | business | 95.7 s |
| INC-0015 | kv-cache-high | inference | 156 s |
| INC-0016 | gpu-memory-high | compute | 156 s |

## bad-deploy

| Layer | Signal | Baseline | During |
|---|---|---|---|
| Business | Task P95 | 4.98 s | 7.31 s |
| Agent | Handoffs | 8.05 % of tasks | 9.76 % of tasks |
| Inference | KV cache used | 0.26 % | 2.34 % |
| Network | Probe through llm-gw minus direct | 0 ms | 1 ms |
| Compute (GPU, simulated) | GPU utilisation | 25.45 % | 46.63 % |
| Database | SQL errors | – | 12.57 /min |
| Logs | ERROR log lines | 5 | 2 |
| Traces | Error spans | 47 | 87 |

| Incident | Alert | Layer | Time to detect |
|---|---|---|---|
| INC-0018 | sql-errors | database | 86.5 s |

## slow-sql

| Layer | Signal | Baseline | During |
|---|---|---|---|
| Inference | KV cache used | 1.56 % | 5.73 % |
| Network | Probe through llm-gw minus direct | 1 ms | 2 ms |
| Compute (GPU, simulated) | GPU utilisation | 22.94 % | 100 % |
| Compute (GPU, simulated) | GPU memory used | 15.99 % | 20.69 % |
| Database | SQL span P95 (traces) | 123 ms | 568 ms |
| Logs | ERROR log lines | 0 | 7 |
| Traces | Error spans | 0 | 55 |

| Incident | Alert | Layer | Time to detect |
|---|---|---|---|
| INC-0019 | sql-slow | database | 133 s |

## network-latency

| Layer | Signal | Baseline | During |
|---|---|---|---|
| Business | Task P95 | 5.31 s | 9.85 s |
| Agent | Handoffs | 5.29 % of tasks | 10.17 % of tasks |
| Inference | KV cache used | 0 % | 1.56 % |
| Network | Injected delay on llm-gw | 0 ms | 400 ms |
| Network | Probe through llm-gw minus direct | 0 ms | 828 ms |
| Compute (GPU, simulated) | GPU utilisation | 22.27 % | 68.45 % |
| Database | SQL span P95 (traces) | 114 ms | 85.52 ms |
| Logs | ERROR log lines | 8 | 1 |
| Traces | Error spans | 50 | 0 |

| Incident | Alert | Layer | Time to detect |
|---|---|---|---|
| INC-0022 | llm-network-path-slow | network | 39 s |

## gpu-xid

| Layer | Signal | Baseline | During |
|---|---|---|---|
| Business | Task P95 | 5.17 s | 8 s |
| API | Gateway 5xx | 0 /s | 0.1 /s |
| Quality | Eval pass rate (worst agent) | 100 % | 66.67 % |
| Agent | Handoffs | 3.45 % of tasks | 17.5 % of tasks |
| Inference | KV cache used | 0.26 % | 6.25 % |
| Network | Probe through llm-gw minus direct | 0 ms | 1 ms |
| Compute (GPU, simulated) | GPU utilisation | 24.77 % | 100 % |
| Compute (GPU, simulated) | XID error code | 0 | 79 |
| Database | SQL span P95 (traces) | 49.82 ms | 35.49 ms |
| Logs | ERROR log lines | 6 | 11 |
| Traces | Error spans | 36 | 90 |

| Incident | Alert | Layer | Time to detect |
|---|---|---|---|
| INC-0025 | gpu-xid-error | compute | 28.7 s |

## llm-crash

| Layer | Signal | Baseline | During |
|---|---|---|---|
| Business | Task success | 89.31 % | 0 % |
| API | Gateway 5xx | 0.02 /s | 0.48 /s |
| Quality | Eval pass rate (worst agent) | 75 % | 0 % |
| Agent | Handoffs | 9.16 % of tasks | 16.43 % of tasks |
| Network | Probe through llm-gw minus direct | 0 ms | 7,116 ms |
| Network | Probes up (min) | 1 | 0 |
| Database | SQL span P95 (traces) | 32.59 ms | 25.76 ms |
| Logs | ERROR log lines | 3 | 90 |
| Traces | Error spans | 28 | 792 |

| Incident | Alert | Layer | Time to detect |
|---|---|---|---|
| INC-0026 | gateway-5xx | api | 75.6 s |
| INC-0027 | error-logs-spike | logs | 75.6 s |
| INC-0028 | probe-failing | network | 75.6 s |
| INC-0029 | task-success-low | business | 75.6 s |

## db-down

| Layer | Signal | Baseline | During |
|---|---|---|---|
| Business | Task success | 92.16 % | 0 % |
| Business | Task P95 | 4.84 s | 9.5 s |
| API | Gateway 5xx | 0.01 /s | 1.41 /s |
| Quality | Eval pass rate (worst agent) | 100 % | 0 % |
| Inference | KV cache used | 0 % | 1.56 % |
| Network | Probe through llm-gw minus direct | 1 ms | 2 ms |
| Compute (GPU, simulated) | GPU utilisation | 1.31 % | 67.51 % |
| Database | Postgres reachable (TCP) | 1 | 0 |
| Database | SQL span P95 (traces) | 33.74 ms | 91.37 ms |
| Logs | ERROR log lines | 5 | 208 |
| Traces | Error spans | 46 | 1,876 |

| Incident | Alert | Layer | Time to detect |
|---|---|---|---|
| INC-0031 | db-unreachable | database | 62.8 s |

## oom-kill

| Layer | Signal | Baseline | During |
|---|---|---|---|
| Business | Task P95 | 7.8 s | 9.38 s |
| API | Gateway 5xx | 0 /s | 1.4 /s |
| Quality | Eval pass rate (worst agent) | 100 % | 0 % |
| Agent | Handoffs | 6.82 % of tasks | 8.89 % of tasks |
| Agent | LLM calls per task | 2.57 | 3.5 |
| Network | Probe through llm-gw minus direct | 1 ms | 2 ms |
| Compute (GPU, simulated) | GPU utilisation | 22.31 % | 25.75 % |
| Database | SQL span P95 (traces) | 82.19 ms | 117 ms |
| Kubernetes | App container restarts | 1 | 5 |
| Logs | ERROR log lines | 3 | 218 |
| Traces | Error spans | 28 | 862 |

| Incident | Alert | Layer | Time to detect |
|---|---|---|---|
| INC-0033 | task-latency-high | business | 26.6 s |
| INC-0034 | error-logs-spike | logs | 26.7 s |
| INC-0035 | gateway-5xx | api | 86.7 s |
| INC-0036 | eval-pass-rate-low | quality | 147 s |
| INC-0037 | pod-restarting | kubernetes | – (added after this run; fired on its restarts) |

The rollout replaced the healthy pod with one that is OOM-killed on start, so the service
went down. Kubernetes events show `BackOff restarting failed container agents`.
