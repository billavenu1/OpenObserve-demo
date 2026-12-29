# How each layer is observed

One request to Acme Insights crosses eight layers. Each layer is watched by a different
collector, lands in OpenObserve as a different signal, and is joined to the others by the same
labels: `k8s_node_name`, `k8s_pod_name`, `k8s_namespace_name` (plus `trace_id` inside the apps).

```
            what users feel ▲
 Business   task success, task P95, cost            app metrics (OTLP)
 Quality    eval pass rate per agent                eval-job metrics (OTLP)
 API        gateway requests, 5xx, latency          FastAPI auto-instrumentation (OTLP)
 Agent      LangGraph nodes, LLM calls, tools       spans + GenAI metrics (OTLP)
 Network    agent→LLM path, health probes           httpcheck, llm-gw /metrics, host network
 Inference  queue, KV cache, TTFT, tokens           vLLM /metrics (Prometheus scrape)
 Compute    GPU util, memory, XID; CPU, memory      DCGM exporter scrape, kubeletstats, hostmetrics
 Database   connections, errors, slow statements    postgresql + tcpcheck receivers, SQL spans
 Kubernetes pods, restarts, OOM, events, logs       k8s_cluster, k8sobjects, filelog
            what explains it ▼
```

## Where each signal comes from (Kubernetes lab)

| Layer | Question it answers | Collected by | Stream / metrics in OpenObserve | Joined on |
|---|---|---|---|---|
| Business | Are users getting answers, how fast, at what cost? | App SDK → OTel agent (OTLP) | `acme_agent_tasks`, `acme_agent_task_duration`, `acme_agent_cost_usd`, `acme_agent_handoffs` | `agent`, `k8s_node_name` |
| Quality | Are the answers still right? | eval-job → OTLP | `acme_eval_pass_rate{agent}` | `agent` |
| API | Is the front door healthy? | FastAPI instrumentation | `http_server_duration_*` by status code; `POST /ask` spans | `service_name`, `trace_id` |
| Agent | Which graph step, which LLM call, which tool? | LangGraph spans, GenAI semconv | spans `invoke_agent`, `graph_node <n>`, `chat <model>`, `execute_tool`; `gen_ai_client_operation_duration`, `gen_ai_client_token_usage` | `trace_id`, `gen_ai_request_model` |
| Network | Is time lost between the agent and the model? | cluster collector: `httpcheck` (direct vs via llm-gw), llm-gw scrape; agent: host network | `httpcheck_duration{http_url}`, `httpcheck_status`, `acme_netem_*`, `system_network_*` | `http_url`, `k8s_node_name` |
| Inference | Is the model server queueing or out of KV cache? | cluster collector scrapes vLLM `/metrics` with Kubernetes discovery | `vllm:num_requests_waiting/running`, `vllm:kv_cache_usage_perc`, `vllm:time_to_first_token_seconds` | `k8s_node_name` (relabelled from the pod) |
| Compute | Is the GPU (or CPU) saturated or failing? | DCGM exporter DaemonSet scrape; agent: `kubeletstats`, `hostmetrics` | `dcgm_fi_dev_*` (simulated), `k8s_pod_cpu_usage`, `k8s_node_*`, `system_*` | `k8s_node_name`, `k8s_pod_name` |
| Database | Is Postgres up, slow or erroring? | cluster collector: `postgresql`, `tcpcheck`; SQL spans from psycopg | `postgresql_*`, `tcpcheck_status`, spans with `db_system=postgresql`, `acme_sql_errors` | `trace_id`, statement |
| Kubernetes | What changed on the platform: restarts, OOM, scheduling? | cluster collector: `k8s_cluster`, `k8sobjects`; agent: `filelog` | `k8s_container_restarts`, `k8s_pod_phase`, stream `k8s_events`, stream `k8s_logs` | `k8s_pod_name`, `k8s_node_name` |
| Incidents | What fired, when, and what was going on? | OpenObserve alerts → incident-bot | streams `incidents`, `timeline`; Grafana annotations | `layer`, time |

## Why the join label matters

A trace shows the agent's view: every span of a request, including the LLM call, carries the
**caller's** node (`acme-worker`). It cannot show that the model server on `acme-worker2` is
busy with a batch job's requests. That is only visible from the inference side:

1. `vllm:num_requests_waiting{k8s_node_name="acme-worker2"}` is high (inference),
2. `vllm:kv_cache_usage_perc{k8s_node_name="acme-worker2"}` is high (inference),
3. `k8s_pod_cpu_usage{k8s_node_name="acme-worker2"}` lists a pod in namespace `batch` (Kubernetes).
   The scenario pins the job there so it shows up; it would slow the agents from any node.

All three share `k8s_node_name`, so one dashboard variable (`$node`) filters every row of the
drill-down dashboard to the same machine. The agent's own metrics carry `k8s_node_name` too, so
the symptom row and the cause rows line up on the same time axis.

## Two collectors, two jobs

- **OTel agent** (DaemonSet, one per node): receives OTLP from apps on the same node
  (`$(NODE_IP):4318`), adds pod metadata (`k8sattributes`), and collects what only the node can see:
  kubelet stats, host metrics, container log files.
- **Cluster collector** (one Deployment): collects what is cluster-wide or remote: Kubernetes
  state and events, Prometheus scrapes of vLLM / DCGM / llm-gw found through Kubernetes service
  discovery, Postgres, and synthetic probes. Its relabel rules copy the scraped pod's node onto
  every series.

## How the scenarios exercise each layer

| Scenario | Layer broken | First layer to show it | What a trace alone would show |
|---|---|---|---|
| noisy-neighbour | Inference (shared model server) | Queue, then KV cache, on `acme-worker2` | "LLM call slow" — no reason |
| bad-deploy | Agent (prompt) | SQL errors, LLM calls per task, handoffs | Failed `run_sql` spans (this one traces do show) |
| slow-sql | Database | SQL span P95, slow statement | A slow `SELECT` span |
| network-latency | Network | Probe through llm-gw vs direct; agent-side vs server-side LLM time | "LLM call slow" — and the server says it is fast |
| gpu-xid | Compute (GPU hardware) | XID error code | Nothing |
| llm-crash | Inference (process down) | Probe failing, 5xx | Errors, without the cause |
| db-down | Database (unreachable) | TCP check to Postgres | Connection errors |
| oom-kill | Kubernetes (rollout) | Container restarts, `BackOff` events | 5xx errors, but not why: OOMKilled is only in Kubernetes |

Results from a real run, with numbers per layer: `docs/scenario-report.md`
(`python scripts/run_scenarios.py`).
