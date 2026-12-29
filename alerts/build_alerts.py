"""Alerts as code for the Acme Insights lab.

    python alerts/build_alerts.py            # write alerts/*.json and docs/runbooks/*.md
    python alerts/build_alerts.py --upload   # also (re)create template, destination and alerts in OpenObserve
    python alerts/build_alerts.py --upload --k8s   # the same, plus the Kubernetes alerts (k8s/lab.ps1 does this)

On a new install some metric streams have no data yet. The upload waits up to ALERT_WAIT seconds
(default 240) for them, then reports any alert it still could not create.

Every alert posts to the incident bot (destination `incident-bot`), which opens and
resolves incidents and writes the timeline. Symptom alerts watch what users feel;
cause alerts watch what predicts or explains it.
"""
import base64
import json
import os
import pathlib
import re
import sys
import time
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
RUNBOOKS = ROOT / "docs" / "runbooks"
WEBHOOK = os.environ.get("ACME_WEBHOOK", "http://incident-bot:8095/alert")  # k8s: incident-bot.acme-apps


def p95(bucket, by="le"):
    return f"histogram_quantile(0.95, sum by ({by}) (rate({bucket}[5m])))"


# name, kind, severity, layer, (promql | sql stream), operator, threshold, summary, checks, fixes
ALERTS = [
    dict(name="task-success-low", kind="symptom", sev=2, layer="business",
         promql='100 * sum(rate(acme_agent_tasks{status="success"}[5m])) / sum(rate(acme_agent_tasks[5m]))',
         op="<", value=80, summary="Fewer than 80% of agent tasks succeed.",
         checks=["Overview: which agent and which status (error or handoff) is growing.",
                 "Agents: tool calls by status, LLM calls per task (looping?).",
                 "Logs: top error messages for agent-service."],
         fixes=["Roll back the last agent-service deploy if errors started with it.",
                "If handoffs: check RAG retrieval score and the docs table."]),
    dict(name="task-latency-high", kind="symptom", sev=2, layer="business",
         promql=p95("acme_agent_task_duration_bucket"), op=">", value=6,
         summary="P95 agent task time is above 6 s.",
         checks=["Agents: average time per LangGraph node shows which step is slow.",
                 "Inference: queue time and time to first token.",
                 "Database: P95 SQL span duration and slowest statements."],
         fixes=["Follow the slow node down to its layer and use that layer's runbook."]),
    dict(name="gateway-5xx", kind="symptom", sev=2, layer="api",
         promql='sum(rate(http_server_duration_count{service_name="gateway",http_status_code=~"5.."}[5m]))',
         op=">", value=0.05, summary="Gateway returns 5xx to users.",
         checks=["Overview: gateway requests by status code (502 = agent failed, 503 = agent unreachable).",
                 "Traces: recent failed agent runs and their status message."],
         fixes=["503: restart or scale agent-service.", "502: follow the failing dependency (LLM or DB)."]),
    dict(name="eval-pass-rate-low", kind="symptom", sev=3, layer="quality",
         promql="min(acme_eval_pass_rate)", op="<", value=75,
         summary="The golden-set eval pass rate dropped below 75% for an agent.",
         checks=["Overview / Agents: which agent fails the golden set.",
                 "Logs: eval-job lines show per-agent pass rates."],
         fixes=["Compare prompts and routing with the last good version; roll back."]),
    dict(name="handoff-rate-high", kind="symptom", sev=3, layer="business",
         promql="100 * sum(rate(acme_agent_handoffs[10m])) / sum(rate(acme_agent_tasks[10m]))",
         op=">", value=20, summary="More than 20% of tasks are handed to a human.",
         checks=["Overview: handoffs by reason (no_relevant_docs, sql_failed)."],
         fixes=["no_relevant_docs: refresh the docs index.", "sql_failed: see the sql-errors runbook."]),
    dict(name="llm-queue-backlog", kind="cause", sev=3, layer="inference",
         promql="sum(vllm:num_requests_waiting)", op=">", value=4,
         summary="Requests are queueing in the LLM server.",
         checks=["Inference: waiting vs running, KV cache usage.",
                 "Timeline: did a batch job (reindex) start sending requests to the same server?",
                 "Ignore GPU memory here: real vLLM reserves most of it at startup, so it is always near full."],
         fixes=["Give batch traffic its own model server replica, or cap its concurrency and max_tokens.",
                "Scale out on queue depth (KEDA on vllm:num_requests_waiting).",
                "Tune --max-num-seqs / --gpu-memory-utilization."]),
    dict(name="ttft-high", kind="cause", sev=3, layer="inference",
         promql=p95("vllm:time_to_first_token_seconds_bucket"), op=">", value=2,
         summary="P95 time to first token is above 2 s.",
         checks=["Inference: queue time vs prefill time.", "Compute: GPU memory and utilisation."],
         fixes=["Same as llm-queue-backlog."]),
    dict(name="kv-cache-high", kind="cause", sev=3, layer="inference",
         promql="max(vllm:kv_cache_usage_perc)", op=">", value=0.9,
         summary="KV cache is above 90%: the server will queue or pre-empt.",
         checks=["Inference: KV cache, waiting requests.", "Timeline: long-generation batch jobs."],
         fixes=["Cap max_tokens for batch traffic; route it to a separate replica."]),
    dict(name="llm-network-path-slow", kind="cause", sev=3, layer="network",
         promql=('max(httpcheck_duration{http_url=~"http://llm-gw[.:].*"}) - '
                 'max(httpcheck_duration{http_url=~"http://llm-sim[.:].*"})'),
         op=">", value=200,
         summary="The same health check is 200 ms slower through the agents' network path (llm-gw) than direct: "
                 "time is lost between the agents and the LLM server, not in it.",
         checks=["Inference: agent-side vs server-side LLM latency (a gap = network).",
                 "Overview: synthetic probe latency per URL.", "Compute: host network errors and drops.",
                 "Inference: injected delay on llm-gw."],
         fixes=["Check the proxy / mesh / DNS between agents and the LLM service; bypass it if needed."]),
    dict(name="gpu-xid-error", kind="cause", sev=1, layer="compute",
         promql="max(dcgm_fi_dev_xid_errors)", op=">", value=0,
         summary="The GPU reported an XID error (simulated in this lab).",
         checks=["Compute: XID code. 79 = GPU fell off the bus, 48 = double-bit ECC, 31 = memory page fault."],
         fixes=["Drain the node, restart the inference pod elsewhere, open a hardware ticket."]),
    dict(name="gpu-memory-high", kind="cause", sev=3, layer="compute",
         promql="100 * max(dcgm_fi_dev_fb_used / (dcgm_fi_dev_fb_used + dcgm_fi_dev_fb_free))",
         op=">", value=90, summary="GPU memory is above 90%.",
         checks=["Inference: KV cache. In this lab the simulated GPU memory follows it.",
                 "Real vLLM reserves most GPU memory at startup: raise this threshold there, or drop the alert."],
         fixes=["Keep other workloads off the GPU; lower --gpu-memory-utilization headroom."]),
    dict(name="sql-errors", kind="cause", sev=3, layer="database",
         promql="60 * sum(rate(acme_sql_errors[5m]))", op=">", value=1,
         summary="Agent-generated SQL is failing (more than 1 per minute).",
         checks=["Database: SQL errors by kind (syntax = prompt/model, timeout = slow query).",
                 "Timeline: was agent-service deployed just before?"],
         fixes=["syntax: roll back the prompt change.", "timeout: see sql-slow."]),
    dict(name="sql-slow", kind="cause", sev=3, layer="database", stream=("traces", "default"),
         sql="""SELECT substr(db_statement, 1, 80) AS statement, approx_percentile_cont(duration, 0.95) / 1000 AS p95_ms
                FROM "default" WHERE db_system = 'postgresql' GROUP BY statement
                HAVING approx_percentile_cont(duration, 0.95) / 1000 > 250""",
         op=">=", value=1, summary="At least one SQL statement has a P95 above 250 ms.",
         checks=["Database: slowest statements, blocks read by source (heap_read = cache misses).",
                 "Postgres: EXPLAIN the statement; look for a sequential scan."],
         fixes=["Add or restore the index; rewrite casts on indexed columns."]),
    # Postgres is down when the collector's postgresql receiver stops reporting backends.
    dict(name="db-unreachable", kind="cause", sev=1, layer="database",
         promql="min(max_over_time(tcpcheck_status[1m]))", op="<", value=1,
         summary="The collector cannot open a TCP connection to Postgres: the database is down or unreachable.",
         checks=["podman ps -a / kubectl get pods: is postgres running?",
                 "Database: connections dropped to zero; agents: run_sql errors."],
         fixes=["Start postgres; check disk and memory on its node."]),
    dict(name="error-logs-spike", kind="cause", sev=3, layer="logs", stream=("logs", "app_logs"),
         sql="""SELECT count(*) AS errors FROM "app_logs" WHERE severity = 'ERROR'
                HAVING count(*) > 25""",
         op=">=", value=1, summary="More than 25 ERROR log lines in 5 minutes.",
         checks=["Logs: top error messages and the trace_id of recent ones."],
         fixes=["Follow the trace_id into the trace to find the failing span."]),
    dict(name="probe-failing", kind="cause", sev=2, layer="network",
         promql='min(max_over_time(httpcheck_status{http_status_class="2xx"}[2m]))', op="<", value=1,
         summary="A synthetic health probe has not returned 2xx for 2 minutes.",
         checks=["Overview: probe up by URL.", "podman ps / kubectl get pods for that service."],
         fixes=["Restart the failing service; check its logs for the crash reason."]),
    # Kubernetes only (k8s_cluster receiver): a container keeps restarting, e.g. OOMKilled in a rollout.
    # A level, not delta()/increase(): those return 0 for this gauge in OpenObserve's PromQL.
    dict(name="pod-restarting", kind="cause", sev=3, layer="kubernetes",
         promql='max(k8s_container_restarts{k8s_namespace_name=~"acme-.*|loadgen|batch|observability"})', op=">", value=2,
         summary="An app container has restarted more than twice (crash loop or OOM kill).",
         checks=["kubectl get pods -A: which pod, and is it CrashLoopBackOff?",
                 "kubectl describe pod: Last State reason (OOMKilled = memory limit).",
                 "Logs: k8s_events stream for BackOff / Killing; was there a rollout just before?"],
         fixes=["Roll back the deployment (kubectl rollout undo) or raise the memory limit."]),
]


def runbook(a):
    lines = [f"# {a['name']}", "", f"**Severity:** sev{a['sev']} · **Layer:** {a['layer']} · "
             f"**Type:** {a['kind']} alert", "", a["summary"], "", "## Condition", "", "```",
             a.get("promql") or " ".join(a["sql"].split()), f"{a['op']} {a['value']}", "```", "",
             "## Check", ""] + [f"1. {c}" for c in a["checks"]] + ["", "## Fix", ""] + \
            [f"- {f}" for f in a["fixes"]] + ["", "Dashboards: http://localhost:5080 (folder default, Acme Insights)."]
    return "\n".join(lines) + "\n"


def to_o2(a):
    # PromQL alerts are attached to the first metric they read.
    expr = re.sub(r"(by|without)\s*\([^)]*\)|\{[^}]*\}|\[[^]]*\]", " ", a.get("promql", ""))
    metrics = [t for t in re.findall(r"[a-zA-Z_:][a-zA-Z0-9_:]*(?![a-zA-Z0-9_:]|\s*\()", expr) if "_" in t or ":" in t]
    stream_type, stream = a.get("stream", ("metrics", metrics[0] if metrics else ""))
    if "promql" in a:
        qc = {"type": "promql", "promql": a["promql"],
              "promql_condition": {"column": "value", "operator": a["op"], "value": a["value"]}}
        # PromQL alerts fire if any point in the period matches; the queries already smooth over 5m,
        # so a short period keeps recovery quick.
        trig = {"period": 2, "operator": ">=", "threshold": 1, "frequency": 1, "frequency_type": "minutes",
                "silence": 0}
    else:
        qc = {"type": "sql", "sql": " ".join(a["sql"].split())}
        trig = {"period": 5, "operator": a["op"], "threshold": a["value"], "frequency": 1,
                "frequency_type": "minutes", "silence": 0}
    return {"name": a["name"], "stream_type": stream_type, "stream_name": stream, "is_real_time": False,
            "query_condition": qc, "trigger_condition": trig, "destinations": ["incident-bot"], "enabled": True,
            "description": f"{a['summary']} | sev={a['sev']};layer={a['layer']};"
                           f"runbook=docs/runbooks/{a['name']}.md",
            "tags": [f"layer:{a['layer']}", f"kind:{a['kind']}", f"sev:{a['sev']}"],
            "context_attributes": {"runbook": f"docs/runbooks/{a['name']}.md"}}


TEMPLATE = {"name": "acme_incident", "type": "http", "title": "", "body": json.dumps({
    "alert_name": "{alert_name}", "stream": "{stream_name}", "value": "{alert_agg_value}",
    "threshold": "{alert_threshold}", "operator": "{alert_operator}", "level": "{alert_level}",
    "triggered": "{alert_trigger_time_str}", "description": "{alert_description}"})}
DESTINATION = {"name": "incident-bot", "type": "http", "url": WEBHOOK, "method": "post",
               "template": "acme_incident", "skip_tls_verify": True}


def env():
    """.env values, overridable from the environment (e.g. O2_URL=http://localhost:5081 for the k8s lab)."""
    vals = dict(l.strip().split("=", 1) for l in (ROOT / ".env").read_text().splitlines() if "=" in l)
    return {**vals, **{k: os.environ[k] for k in ("O2_URL", "O2_USER", "O2_PASSWORD") if k in os.environ}}


def api(method, path, body=None, v2=False):
    e = env()
    auth = base64.b64encode(f"{e['O2_USER']}:{e['O2_PASSWORD']}".encode()).decode()
    url = f"{e['O2_URL']}/api/{'v2/' if v2 else ''}default{path}"
    req = urllib.request.Request(url, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": f"Basic {auth}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req) as r:
        raw = r.read()
        return json.loads(raw) if raw else {}


def upsert(path, name, body):
    try:
        api("PUT", f"{path}/{name}", body)
    except urllib.error.HTTPError:
        api("POST", path, body)


def main():
    RUNBOOKS.mkdir(parents=True, exist_ok=True)
    out = ROOT / "alerts"
    for a in ALERTS:
        (RUNBOOKS / f"{a['name']}.md").write_text(runbook(a), encoding="utf-8", newline="\n")
        (out / f"{a['name']}.json").write_text(json.dumps(to_o2(a), indent=2), encoding="utf-8", newline="\n")
    print(f"wrote {len(ALERTS)} alerts and runbooks")
    if "--upload" not in sys.argv:
        return
    upsert("/alerts/templates", TEMPLATE["name"], TEMPLATE)
    upsert("/alerts/destinations", DESTINATION["name"], DESTINATION)
    existing = {x["name"]: x.get("alert_id") or x.get("id") for x in api("GET", "/alerts", v2=True).get("list", [])}
    wanted = {a["name"] for a in ALERTS}
    for name, alert_id in existing.items():
        if name not in wanted:  # removed from code -> removed from OpenObserve
            api("DELETE", f"/alerts/{alert_id}", v2=True)
            print(f"  deleted {name}")
    pending = []
    for a in ALERTS:
        if a["layer"] == "kubernetes" and "--k8s" not in sys.argv:
            print(f"  skipped {a['name']}: Kubernetes lab only (add --k8s)")
        else:
            pending.append(a)
    deadline = time.time() + int(os.environ.get("ALERT_WAIT", "240"))
    while pending:
        waiting = []
        for a in pending:
            body = to_o2(a)
            if a["name"] in existing:
                api("DELETE", f"/alerts/{existing.pop(a['name'])}", v2=True)
            try:
                api("POST", "/alerts", body, v2=True)
                print(f"  created {a['name']}")
            except urllib.error.HTTPError as e:
                msg = e.read().decode()[:300]
                if e.code == 404 and "not found" in msg and time.time() < deadline:
                    waiting.append(a)  # its stream has no data yet
                else:
                    print(f"  FAILED {a['name']}: {msg}")
        if waiting:
            print(f"  waiting for data in {', '.join(to_o2(a)['stream_name'] for a in waiting)}")
            time.sleep(20)
        pending = waiting


if __name__ == "__main__":
    main()
