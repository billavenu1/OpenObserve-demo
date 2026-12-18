"""Run every chaos scenario in turn and record what each layer of the stack showed.

    python scripts/run_scenarios.py                       # Kubernetes lab (default)
    python scripts/run_scenarios.py --lab podman          # Podman lab
    python scripts/run_scenarios.py --only slow-sql,gpu-xid --hold 150 --recover 120

For each scenario: read every layer signal at baseline, start the chaos, keep it on for
--hold seconds, then read the worst value of each signal during that window, list the
incidents the alerts opened (with time to detect), heal, and wait --recover seconds.
Writes docs/scenario-report.md and docs/scenario-report.json.
"""
import argparse
import base64
import json
import pathlib
import subprocess
import sys
import time
import urllib.parse
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
LABS = {
    "k8s": dict(o2="http://localhost:5081", bot="http://localhost:8096"),
    "podman": dict(o2="http://localhost:5080", bot="http://localhost:8095"),
}
SCENARIOS = ["noisy-neighbour", "bad-deploy", "slow-sql", "network-latency", "gpu-xid",
             "llm-crash", "db-down", "oom-kill"]

# layer, signal, PromQL, unit, "worst" direction (max = higher is worse)
SIGNALS = [
    ("Business", "Task success", '100 * sum(rate(acme_agent_tasks{status="success"}[2m])) / sum(rate(acme_agent_tasks[2m]))', "%", "min"),
    ("Business", "Task P95", "histogram_quantile(0.95, sum by (le) (rate(acme_agent_task_duration_bucket[2m])))", "s", "max"),
    ("API", "Gateway 5xx", 'sum(rate(http_server_duration_count{service_name="gateway",http_status_code=~"5.."}[2m]))', "/s", "max"),
    ("Quality", "Eval pass rate (worst agent)", "min(acme_eval_pass_rate)", "%", "min"),
    ("Agent", "Handoffs", "100 * sum(rate(acme_agent_handoffs[2m])) / sum(rate(acme_agent_tasks[2m]))", "% of tasks", "max"),
    ("Agent", "LLM calls per task", "sum(rate(acme_agent_llm_calls_per_task_sum[2m])) / sum(rate(acme_agent_llm_calls_per_task_count[2m]))", "", "max"),
    ("Agent", "Agent-side LLM call P95", "histogram_quantile(0.95, sum by (le) (rate(gen_ai_client_operation_duration_bucket[2m])))", "s", "max"),
    ("Inference", "Requests waiting", "sum(vllm:num_requests_waiting)", "", "max"),
    ("Inference", "KV cache used", "100 * max(vllm:kv_cache_usage_perc)", "%", "max"),
    ("Inference", "Server-side TTFT P95", "histogram_quantile(0.95, sum by (le) (rate(vllm:time_to_first_token_seconds_bucket[2m])))", "s", "max"),
    ("Network", "Injected delay on llm-gw", "max(acme_netem_delay_ms)", "ms", "max"),
    ("Network", "Probe through llm-gw minus direct", 'max(httpcheck_duration{http_url=~"http://llm-gw[.:].*"}) - max(httpcheck_duration{http_url=~"http://llm-sim[.:].*"})', "ms", "max"),
    ("Network", "Probes up (min)", 'min(httpcheck_status{http_status_class="2xx"})', "", "min"),
    ("Compute (GPU, simulated)", "GPU utilisation", "max(dcgm_fi_dev_gpu_util)", "%", "max"),
    ("Compute (GPU, simulated)", "GPU memory used", "100 * max(dcgm_fi_dev_fb_used / (dcgm_fi_dev_fb_used + dcgm_fi_dev_fb_free))", "%", "max"),
    ("Compute (GPU, simulated)", "XID error code", "max(dcgm_fi_dev_xid_errors)", "", "max"),
    ("Database", "Postgres reachable (TCP)", "min(tcpcheck_status)", "", "min"),
    ("Database", "SQL errors", "60 * sum(rate(acme_sql_errors[2m]))", "/min", "max"),
    ("Database", "Postgres backends", "sum(postgresql_backends)", "", "min"),
    ("Kubernetes", "App container restarts", 'max(k8s_container_restarts{k8s_namespace_name=~"acme-.*|loadgen|batch|observability"})', "", "max"),
]
# Trace and log signals come from SQL over the window.
SQL_SIGNALS = [
    ("Database", "SQL span P95 (traces)", "traces", "default",
     "SELECT approx_percentile_cont(duration, 0.95) / 1000 AS v FROM \"default\" WHERE db_system = 'postgresql'", "ms"),
    ("Logs", "ERROR log lines", "logs", "app_logs",
     "SELECT count(*) AS v FROM \"app_logs\" WHERE severity = 'ERROR'", ""),
    ("Traces", "Error spans", "traces", "default",
     "SELECT count(*) AS v FROM \"default\" WHERE span_status = 'ERROR'", ""),
]


def env():
    return dict(l.strip().split("=", 1) for l in (ROOT / ".env").read_text().splitlines() if "=" in l)


E = env()
AUTH = "Basic " + base64.b64encode(f"{E['O2_USER']}:{E['O2_PASSWORD']}".encode()).decode()


def get(url, auth=True, data=None):
    req = urllib.request.Request(url, data=json.dumps(data).encode() if data else None,
                                 headers={"Authorization": AUTH, "Content-Type": "application/json"} if auth else {})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


def promql_range(o2, q, start, end, step=15):
    qs = urllib.parse.urlencode({"query": q, "start": int(start), "end": int(end), "step": step})
    try:
        res = get(f"{o2}/api/default/prometheus/api/v1/query_range?{qs}")["data"]["result"]
    except Exception:
        return []
    return [float(v) for s in res for _, v in s["values"] if v not in ("NaN", "+Inf", "-Inf")]


def sql_value(o2, typ, sql, start, end):
    body = {"query": {"sql": sql, "start_time": int(start * 1e6), "end_time": int(end * 1e6), "from": 0, "size": 1}}
    try:
        hits = get(f"{o2}/api/default/_search?type={typ}", data=body)["hits"]
        return float(hits[0]["v"]) if hits and hits[0].get("v") is not None else None
    except Exception:
        return None


def snapshot(o2, start, end, worst=True):
    """Value of each signal: the worst point in [start, end] (or the last point for a baseline)."""
    out = {}
    for layer, name, q, unit, direction in SIGNALS:
        vals = promql_range(o2, q, start, end)
        if not vals:
            out[name] = None
        elif worst:
            out[name] = max(vals) if direction == "max" else min(vals)
        else:
            out[name] = vals[-1]
    for layer, name, typ, _stream, sql, unit in SQL_SIGNALS:
        out[name] = sql_value(o2, typ, sql, start, end)
    return out


def chaos(lab, scenario, action):
    if lab == "k8s":
        cmd = ["powershell", "-NoProfile", "-File", str(ROOT / "k8s" / "lab.ps1"), "chaos", scenario, action]
    else:
        cmd = ["powershell", "-NoProfile", "-File", str(ROOT / "scripts" / "chaos.ps1"), "-Scenario", scenario]
        cmd += ["-Stop"] if action == "stop" else []
    subprocess.run(cmd, capture_output=True, text=True, timeout=300)


def fmt(v, unit):
    if v is None:
        return "–"
    s = f"{v:,.0f}" if abs(v) >= 100 else f"{v:.2f}".rstrip("0").rstrip(".")
    return f"{s} {unit}".strip()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--lab", choices=LABS, default="k8s")
    ap.add_argument("--only", default="")
    ap.add_argument("--hold", type=int, default=180)
    ap.add_argument("--recover", type=int, default=150)
    a = ap.parse_args()
    lab = LABS[a.lab]
    todo = [s for s in SCENARIOS if not a.only or s in a.only.split(",")]
    if a.lab == "podman":
        todo = [s for s in todo if s != "oom-kill"]
    units = {name: unit for _l, name, _q, unit, _d in SIGNALS}
    units.update({name: unit for _l, name, _t, _s, _q, unit in SQL_SIGNALS})
    layers = [(l, n) for l, n, *_ in SIGNALS] + [(l, n) for l, n, *_ in SQL_SIGNALS]
    out_json = ROOT / "docs" / "scenario-report.json"
    # --only re-runs some scenarios and keeps the others' earlier results.
    old = json.loads(out_json.read_text()) if a.only and out_json.exists() else []
    results = [r for r in old if r["scenario"] not in todo]
    for s in todo:
        t0 = time.time()
        base = snapshot(lab["o2"], t0 - 120, t0, worst=False)
        base.update({n: sql_value(lab["o2"], t, q, t0 - a.hold, t0) for _l, n, t, _s, q, _u in SQL_SIGNALS})
        print(f"[{time.strftime('%H:%M:%S')}] start {s}", flush=True)
        chaos(a.lab, s, "start")
        time.sleep(a.hold)
        t1 = time.time()
        during = snapshot(lab["o2"], t0, t1)
        incidents = [i for i in get(f"{lab['bot']}/incidents", auth=False)["open"]
                     + get(f"{lab['bot']}/incidents", auth=False)["resolved"] if i.get("opened_at", 0) >= t0]
        incidents.sort(key=lambda i: i["opened_at"])
        chaos(a.lab, s, "stop")
        print(f"[{time.strftime('%H:%M:%S')}] stop {s}: {[i['alert'] for i in incidents]}", flush=True)
        results.append(dict(scenario=s, started=t0, ended=t1, baseline=base, during=during,
                            incidents=[{k: i.get(k) for k in ("incident_id", "alert", "layer", "severity",
                                                               "time_to_detect_s")} for i in incidents]))
        results.sort(key=lambda r: SCENARIOS.index(r["scenario"]))
        out_json.write_text(json.dumps(results, indent=2))
        time.sleep(a.recover)

    # Markdown report: one section per scenario, only the signals that moved.
    md = [f"# Scenario report ({a.lab} lab, {time.strftime('%Y-%m-%d %H:%M')})", "",
          "Each scenario ran for 3 to 4 minutes. *Baseline* is the last value before it started; "
          "*during* is the worst value while it ran. Signals that did not move are left out.", ""]
    for r in results:
        md += [f"## {r['scenario']}", "", "| Layer | Signal | Baseline | During |", "|---|---|---|---|"]
        for layer, name in layers:
            b, d = r["baseline"].get(name), r["during"].get(name)
            if d is None and b is None:
                continue
            if b is not None and d is not None and abs(d - b) <= max(0.15 * abs(b), 0.05):
                continue
            md.append(f"| {layer} | {name} | {fmt(b, units[name])} | {fmt(d, units[name])} |")
        md += ["", "| Incident | Alert | Layer | Time to detect |", "|---|---|---|---|"]
        md += [f"| {i['incident_id']} | {i['alert']} | {i['layer']} | "
               f"{fmt(i['time_to_detect_s'], 's') if (i['time_to_detect_s'] or -1) >= 0 else '–'} |"
               for i in r["incidents"]] or ["| – | no alert fired | | |"]
        md.append("")
    (ROOT / "docs" / "scenario-report.md").write_text("\n".join(md), encoding="utf-8")
    print("wrote docs/scenario-report.md")


if __name__ == "__main__":
    sys.exit(main())
