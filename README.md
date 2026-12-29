# Acme Insights: a full-stack AI observability lab

[![CI](https://github.com/billavenu1/OpenObserve-demo/actions/workflows/ci.yml/badge.svg)](https://github.com/billavenu1/OpenObserve-demo/actions/workflows/ci.yml)

One view from the GPU to the agent. This lab runs a small agentic data-analysis service for a
fictional company, Acme Insights, and watches every layer under it: the agents, the LLM server,
the (simulated) GPU, Postgres, the network and Kubernetes. Logs, metrics and traces go through the
**OpenTelemetry Collector** into **OpenObserve**, which holds the dashboards, alerts, incidents and
timeline. You can then break it eight different ways and see how fast each fault is caught.

No GPU is needed. The LLM is a vLLM-compatible simulator, and the GPU metrics are simulated from
its load. Everything runs on a laptop under rootless Podman.

![Every source goes through two OTel collectors into OpenObserve; alerts call the incident bot, which writes incidents and dashboard markers back](docs/images/architecture.svg)

The service itself:

```
loadgen ─► gateway (FastAPI) ─► agents (LangGraph: sql-analyst, rag, report)
                                   ├─► llm-gw ─► llm-sim  (vLLM-compatible, real vllm:* metrics)
                                   └─► postgres (pgvector: sales data and docs)
eval-job ─► gateway (golden questions)        reindex-job ─► llm-sim (the noisy neighbour)
fake-dcgm ◄─ reads llm-sim load, emits DCGM GPU metrics

apps (OTLP) + scrapes (vLLM, DCGM, llm-gw, Postgres, host, probes) ─► OTel Collector ─► OpenObserve
OpenObserve alerts ─► incident-bot ─► incidents and timeline streams, markers on the dashboards
```

**Contents:** [What you need](#what-you-need) ·
[Run it: Podman lab](#run-it-podman-lab-quick-start) ·
[Run it: Kubernetes lab](#run-it-kubernetes-lab) · [Take the tour](#take-the-tour) ·
[Break it](#break-it-chaos-scenarios) · [Troubleshooting](#troubleshooting) ·
[Reference](#reference) · [Licence](#licence)

## What you need

| Tool | Version tested | Notes |
|---|---|---|
| Windows 11 | 26200 | The PowerShell scripts were tested on Windows. On Linux and macOS, see the note below |
| Podman | 5.5 | A rootless machine with 8 CPUs and 8 GB of memory |
| Python | 3.13 (3.10 or later) | Standard library only: no `pip install` needed |
| PowerShell | 5.1 (Windows) or 7 | Runs `scripts/*.ps1` and `k8s/lab.ps1` |
| Git | any | |

Create the Podman machine once, if you don't have one:

```powershell
podman machine init --cpus 8 --memory 8192
podman machine start
```

If you already had another Podman machine, the commands below still go to that one. Make the new
machine the default first:

```powershell
podman system connection default podman-machine-default
```

The Kubernetes lab installs its own `kind`, `kubectl` and `helm` inside the Podman machine, so you
don't need them on your computer.

Linux and macOS: the Podman lab scripts run under PowerShell 7 (`pwsh`). `k8s/lab.ps1` assumes
the Windows Podman machine, so on Linux run `k8s/up.sh`, `k8s/chaos.sh` and `k8s/down.sh` with
`sh` directly. This has not been tested.

## Run it: Podman lab (quick start)

Plain containers on one network. The first start downloads several images, so allow some time.

**1. Get the code and set the logins.**

```powershell
git clone https://github.com/billavenu1/OpenObserve-demo.git
cd OpenObserve-demo
Copy-Item .env.example .env
notepad .env
```

Choose your own passwords in `.env`. Every script reads its logins from there; `.env` is never
committed.

**2. Build the app image.**

```powershell
podman build -t localhost/acme-app:dev -f apps/Containerfile apps
```

Grafana is optional, and everything works without it. If you want it, also build its image:

```powershell
podman build -t localhost/acme-grafana:dev -f grafana/Containerfile grafana
```

**3. Start the lab.**

```powershell
./scripts/up.ps1
```

The first time, it downloads four pinned images (`pulling <image>`). Then it prints
`started <name>` for each container: OpenObserve, Postgres, the LLM simulator, the Collector and
the apps. Add `-Grafana` to start Grafana too: `./scripts/up.ps1 -Grafana`.

**4. Load the dashboards and alerts into OpenObserve.**

```powershell
python dashboards/build_dashboards.py --upload
python alerts/build_alerts.py --upload
```

On a new install, an alert can only be created once its stream has data, so the alert upload
may print `waiting for data in <stream>` for a minute or two. It prints `skipped pod-restarting`
here: that alert needs the Kubernetes lab.

**5. Check that data is flowing.** Wait about 5 minutes for the load generator to fill the
charts, then run:

```powershell
python dashboards/check_dashboards.py
```

Every panel should print `ok`. Panels that are empty when nothing is wrong are expected, such as
"Pods not running", and the whole Kubernetes board in this lab (there are no pods here).

**6. Open OpenObserve** at http://localhost:5080 and sign in with `O2_USER` and `O2_PASSWORD` from
`.env`. Go to **Dashboards** → **Acme Insights · 0 Full-stack drill-down**. Then
[take the tour](#take-the-tour).

| URL | What |
|---|---|
| http://localhost:5080 | OpenObserve: dashboards, logs, metrics, traces, alerts |
| http://localhost:8080/docs | The service's API |
| http://localhost:8095/incidents | Open and resolved incidents |
| http://localhost:3000 | Grafana, only with `-Grafana` (`GRAFANA_USER` and `GRAFANA_PASSWORD`) |

**To stop:** `./scripts/down.ps1`. Data volumes are kept, so `./scripts/up.ps1` brings it back
with its history. To restart only some containers: `./scripts/up.ps1 -Only gateway,agents`.

## Run it: Kubernetes lab

The same service on a 3-node kind cluster, collected the way you would in production: an OTel
agent on every node (DaemonSet) and one cluster collector. It adds the Kubernetes layer and a
separate "GPU" node for the LLM.

**1. Stop the Podman lab first.** Both together do not fit in 8 GB.

```powershell
./scripts/down.ps1
```

**2. Do steps 1 and 2 of the Podman lab** if you have not already (`.env` and the app image).

**3. Create the cluster and deploy everything.**

```powershell
./k8s/lab.ps1 up
```

To add Grafana, build its image (step 2) and run `./k8s/lab.ps1 up grafana` instead.

This installs `kind`, `kubectl` and `helm` in the Podman machine, creates the cluster, loads the
images into it, deploys the apps and both collectors, and uploads the dashboards and alerts. The
first run downloads tools and images, so it is the slowest. Running it again is safe: it keeps
what is already there.

**4. Check that every pod is running.**

```powershell
./k8s/lab.ps1 kubectl get pods -A -o wide
```

**5. Open OpenObserve** at http://localhost:5081 (note the port: 5081, not 5080).

| URL | What |
|---|---|
| http://localhost:5081 | OpenObserve |
| http://localhost:8081/docs | The service's API |
| http://localhost:8096/incidents | Open and resolved incidents |
| http://localhost:3001 | Grafana, only with `up grafana` |

| Node | Labels | Runs |
|---|---|---|
| acme-control-plane | | Kubernetes control plane |
| acme-worker | `role=apps` | OpenObserve, Postgres, Grafana (if added), gateway, agents, bots, load generator, llm-gw |
| acme-worker2 | `role=inference`, `gpu.sim=true` | llm-sim, the DCGM exporter, and (by mistake, on purpose) the re-index job |

**After restarting your computer:**

```powershell
podman machine start
./k8s/lab.ps1 start
```

**To remove the cluster:** `./k8s/lab.ps1 down`.

## Take the tour

Open **Acme Insights · 0 Full-stack drill-down** and read it top to bottom, the way you debug:

1. **Incidents**: what fired, by layer, and the latest timeline entries.
2. **Agent (the symptom)**: task success, task P95, and agent-side vs server-side LLM time.
3. **Inference (the mechanism)**: time to first token, waiting vs running requests, KV cache.
4. **GPU (the confirmation)**: utilisation, memory, XID errors.
5. **Who else is on this node (the cause)**: CPU and memory per namespace on the same node.
6. **Database, network, host and probes.**

The **Node** filter at the top filters every row to the same machine. Chaos runs show as shaded
ranges on every chart, and incidents and deploys as vertical lines.

The other boards go deeper into one layer each: see [Dashboards](#dashboards).

## Break it (chaos scenarios)

Each scenario breaks one layer. The drill-down board shows the fault where it starts and the
symptom where users feel it. This is the noisy-neighbour run, from the bottom up:

![A batch job floods the model server, all 8 request slots are busy, requests queue, and LLM calls slow from 1 s to 7 to 13 s](docs/images/chain-of-cause.svg)

Start a scenario, watch the drill-down for 3 to 5 minutes, then stop it:

```powershell
./k8s/lab.ps1 chaos noisy-neighbour          # Kubernetes lab
./k8s/lab.ps1 chaos noisy-neighbour stop

./scripts/chaos.ps1 -Scenario noisy-neighbour         # Podman lab
./scripts/chaos.ps1 -Scenario noisy-neighbour -Stop
./scripts/chaos.ps1 -List
```

| Scenario | Layer | What happens | Alerts that fire |
|---|---|---|---|
| noisy-neighbour | inference | A re-index batch job floods the LLM server and fills its request slots and KV cache | llm-queue-backlog, ttft-high, task-latency-high, kv-cache-high, gpu-memory-high |
| bad-deploy | agent | A prompt change in v1.3.0 makes invalid SQL; the graph retries and hands off | sql-errors |
| slow-sql | database | Revenue queries lose their index | sql-slow |
| network-latency | network | 400 ms added between the agents and the LLM | llm-network-path-slow |
| gpu-xid | compute | Simulated XID 79 ("fell off the bus") | gpu-xid-error |
| llm-crash | inference | The LLM server stops | gateway-5xx, probe-failing, error-logs-spike, task-success-low |
| db-down | database | Postgres stops | db-unreachable |
| oom-kill (Kubernetes only) | kubernetes | The agents' memory limit is cut; the pod is OOM-killed and crash-loops | task-latency-high, error-logs-spike, gateway-5xx, pod-restarting |

Each start and stop is posted to the incident bot, so it lands on the timeline and becomes the
starting point for **time to detect**.

**Run all eight and record the results:**

```powershell
python scripts/run_scenarios.py --lab k8s          # or --lab podman (7 scenarios, no oom-kill)
python scripts/run_scenarios.py --only gpu-xid,db-down
```

Each scenario holds the fault for 3 minutes and then waits for recovery, so the full run takes
about an hour. `--hold 120` shortens it, but alerts that need several minutes of evidence (KV
cache, GPU memory) may not fire. Results go to `docs/scenario-report.md`; the latest run is
already there.

**Read two of the numbers with care.** Task and LLM-call P95 values are estimates: the apps use
OpenTelemetry's default histogram buckets (0, 5, 10, 25, 50 s and up), so 44 s only means
"between 25 and 50". GPU memory is simulated from the KV cache; a real vLLM server reserves most
of its GPU memory at startup, so that line would barely move.

## Troubleshooting

| Problem | Fix |
|---|---|
| `set: - invalid option` when a `.sh` script runs | The file was checked out with Windows line endings. `.gitattributes` keeps them as LF: delete the `.sh` files and run `git checkout -- k8s` |
| OpenObserve does not answer after a reboot | `podman machine start`, then `./scripts/up.ps1` (Podman lab) or `./k8s/lab.ps1 start` (Kubernetes lab) |
| Sign-in fails after you changed `.env` | OpenObserve keeps the password it was first started with. Change it in OpenObserve (**IAM** → **Users**), or delete the lab's data volume and start again |
| A pod shows `ErrImageNeverPull` | The image is not in the cluster. Run `./k8s/lab.ps1 up` again: it reloads every image |
| A panel is empty | Wait 5 minutes after starting, then run `python dashboards/check_dashboards.py`. Some panels are empty when everything is healthy |
| `podman` commands fail to connect, or act on a different machine | Another Podman machine is the default. Run `podman system connection default podman-machine-default` |
| The alert upload prints `FAILED <alert>: Stream ... not found` | That stream got no data within 4 minutes. Let the lab run a few more minutes and upload again, or set `ALERT_WAIT=600` |
| The markers are gone from the charts | Re-uploading a dashboard gives it a new id. `--upload` rebuilds them; or run `python dashboards/annotate.py` |
| Everything is slow or pods are evicted | Both labs are running at once, and together they don't fit in 8 GB. Stop one |

## Reference

### Dashboards

All boards are in OpenObserve, built from code by `dashboards/build_dashboards.py` (the JSON is in
`dashboards/`).

| # | Dashboard | Shows |
|---|---|---|
| 0 | Full-stack drill-down | One row per layer, from incidents and the agent down to the GPU and the node, with a **Node** filter |
| 1 | Service overview | Task success, tasks per minute, P95, cost, handoffs, eval pass rate, probes |
| 2 | Agents and LLM calls | Agent P95, LangGraph node time, tokens, tool calls, slowest LLM calls |
| 3 | Inference (vLLM) | TTFT, TPOT, queue time, waiting vs running, KV cache, agent-side vs server-side LLM time |
| 4 | Compute | Simulated GPU (utilisation, memory, power, temperature, XID) and host CPU, memory, network |
| 5 | Database | Connections, commits, row operations, cache reads, SQL P95, SQL errors, slowest statements |
| 6 | Logs | Volume by severity, errors by service, top messages, latest errors with `trace_id` |
| 7 | Traces | Spans and errors by service, P95 per operation, failed agent runs |
| 8 | Incidents and timeline | Opened, still open, MTTD, MTTR, by layer, incident register, timeline |
| 9 | Kubernetes (Kubernetes lab) | Pods per node, restarts, node and pod CPU and memory, deployments, warning events, container logs |

**Markers:** the incident bot draws chaos runs (ranges), incidents and deploys (lines) on every
time-series chart, using OpenObserve's dashboard annotations API. `dashboards/annotate.py`
rebuilds them from the `incidents` and `timeline` streams.

**Grafana (optional):** `grafana/build_grafana.py` writes the same PromQL boards for Grafana,
reading OpenObserve as a Prometheus data source. OpenObserve has everything; Grafana is there for
teams that already use it. Turn it on with `./scripts/up.ps1 -Grafana` or
`./k8s/lab.ps1 up grafana`; the incident bot then draws its markers there too.

### Alerts and incidents

`alerts/build_alerts.py` defines 17 alerts across the business, quality, API, agent, network,
inference, compute, database, Kubernetes and logs layers. Each has a runbook in `docs/runbooks/`.
`--upload` waits up to `ALERT_WAIT` seconds (default 240) for each alert's stream to get data, and
skips the Kubernetes alert unless you add `--k8s` (`./k8s/lab.ps1 up` does). Every alert calls
the incident bot, which:

- opens one incident per alert (`INC-0001`, …) with its severity, layer and runbook;
- records **time to detect** from the latest chaos start, and resolves the incident after 3
  minutes without a new alert (**time to resolve**);
- writes the `incidents` and `timeline` streams and draws markers on the dashboards;
- exports `acme_incidents_*` metrics.

Those two streams are what an agent needs to explain a failure on its own: every incident, with
every layer's signals under the same node and pod labels. That is the next step this lab points
at, the same idea as NVIDIA's [AutoFA](https://huggingface.co/blog/nvidia/autofa) for eval runs:

![An incident opens, an agent reads every layer and labels the cause with evidence, a person approves, and a new detector joins the alerts](docs/images/failure-analysis-loop.svg)

### How each layer is collected

See `docs/observability-by-layer.md`: which collector reads each layer, where it lands in
OpenObserve, and the labels that join them.

### Telemetry rules

- Every signal carries `service.name`, `k8s.node.name`, `k8s.pod.name` and
  `k8s.namespace.name`. Scraped metrics get `k8s_node_name` from the Collector's relabel rules.
  That label is what joins the layers.
- One trace runs from the load generator through the gateway and the agent's graph nodes to each
  LLM call and SQL query.
- LLM spans follow the OpenTelemetry GenAI conventions (`gen_ai.operation.name`,
  `gen_ai.request.model`, `gen_ai.usage.*`).
- Logs go over OTLP and carry `trace_id` and `span_id`.
- Metric labels stay low-cardinality (agent, status, tool, model, node). IDs live on spans only.

### Repository layout

| Path | What |
|---|---|
| `apps/acme/` | The service (gateway, agents), load generator, eval job, re-index job, LLM proxy, fake DCGM, incident bot |
| `otel/collector.yaml` | Collector config for the Podman lab |
| `k8s/` | kind config, manifests, Helm values for both collectors, `lab.ps1`, chaos script |
| `dashboards/` | Dashboard builder, panel checker, marker rebuild, dashboard JSON |
| `alerts/` | Alert builder and alert JSON |
| `docs/` | Per-layer collection notes, scenario report, runbooks, diagrams (`docs/images/`) |
| `scripts/` | Podman lab start, stop and chaos; `run_scenarios.py` |
| `grafana/` | Optional Grafana image, provisioning and boards |
| `db/seed.sql` | Sales schema, sample data and docs for the RAG agent |
| `.github/workflows/ci.yml` | Checks on every push: Python compiles, generated JSON matches the builders, JSON and YAML parse, shell and PowerShell scripts are clean |

### Versions

Everything is pinned to the versions the lab was tested with, so a fresh clone gets the same lab.

| Component | Version | Set in |
|---|---|---|
| OpenObserve | `v1.0.4` | `scripts/up.ps1`, `k8s/manifests/00-platform.yaml`, `k8s/up.sh` |
| LLM simulator (llm-d-inference-sim) | `v0.11.2` | `scripts/up.ps1`, `k8s/manifests/20-inference.yaml`, `k8s/up.sh` |
| OpenTelemetry Collector (contrib) | `0.156.0` | `scripts/up.ps1`, `k8s/helm/*.yaml` |
| OpenTelemetry Collector Helm chart | `0.185.0` | `k8s/up.sh` |
| Postgres 17 with pgvector | `1.0.0-pg17-bookworm` | `scripts/up.ps1`, `k8s/manifests/00-platform.yaml`, `k8s/up.sh` |
| Grafana (optional) | `13.4.0` | `grafana/Containerfile` |
| Python base image | `3.11-slim` | `apps/Containerfile` |
| kind, kubectl, helm | `v0.33.0`, `v1.38.0`, `v4.3.3` | `k8s/install-tools.sh` |

To move to a newer OpenObserve, change its tag in those three files, run the lab, and run
`python dashboards/check_dashboards.py` to confirm every panel still answers.

### Lab-only settings

These make the lab work on a laptop. Do not copy them to production:

- OpenObserve runs with `ZO_SKIP_SSRF_CHECKS=true`, so alerts can call the incident bot on a
  private address.
- The OTel agent's `kubeletstats` receiver skips TLS verification, because kind's kubelet
  certificate has no IP addresses in it.
- Passwords live in a plain `.env` file.

### Moving to real GPUs

Replace `fake-dcgm` with NVIDIA's DCGM exporter and `llm-sim` with vLLM. The metric names,
dashboards and alerts stay the same; the GPU values become real. This has not been tested yet.
Raise or drop the `gpu-memory-high` alert there: vLLM reserves most of the GPU memory at startup.

## Licence

MIT. See [LICENSE](LICENSE).
