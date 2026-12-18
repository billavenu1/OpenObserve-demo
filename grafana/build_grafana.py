"""Generates Grafana dashboards from the same definitions as the OpenObserve ones.

    python grafana/build_grafana.py      # writes grafana/dashboards/*.json (provisioned at startup)

PromQL panels are converted one to one and read OpenObserve through a Prometheus
data source. SQL panels (traces and logs) stay in OpenObserve; each Grafana
dashboard links there. Every dashboard shows the incident bot's annotations.
Also adds the article's "full-stack drill-down" dashboard with a $node variable.
"""
import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "dashboards"))
import build_dashboards as o2  # noqa: E402

OUT = ROOT / "grafana" / "dashboards"
DS = {"type": "prometheus", "uid": "openobserve-prom"}
UNITS = {"percent": "percent", "seconds": "s", "ms": "ms", "bytes": "bytes"}

ANNOTATIONS = {"list": [
    {"builtIn": 1, "datasource": {"type": "grafana", "uid": "-- Grafana --"}, "enable": True, "hide": True,
     "iconColor": "rgba(0, 211, 255, 1)", "name": "Annotations & Alerts", "type": "dashboard"},
    {"datasource": {"type": "grafana", "uid": "-- Grafana --"}, "enable": True, "iconColor": "red",
     "name": "Incidents", "target": {"type": "tags", "tags": ["incidents"], "matchAny": True, "limit": 200}},
    {"datasource": {"type": "grafana", "uid": "-- Grafana --"}, "enable": True, "iconColor": "orange",
     "name": "Chaos and deploys", "target": {"type": "tags", "tags": ["timeline"], "matchAny": True, "limit": 200}},
]}


def legend(fmt):
    return re.sub(r"\{(\w+)\}", r"{{\1}}", fmt)


def panel(pid, title, kind, queries, pos, unit=None, description="", decimals=2):
    gtype = "stat" if kind == "metric" else "timeseries"
    custom = {"lineWidth": 1, "fillOpacity": 10, "showPoints": "never", "spanNulls": True}
    if kind in ("area", "area-stacked"):
        custom["fillOpacity"] = 35
    if kind == "area-stacked":
        custom["stacking"] = {"mode": "normal", "group": "A"}
    if kind == "bar":
        custom.update({"drawStyle": "bars", "fillOpacity": 70, "stacking": {"mode": "normal", "group": "A"}})
    p = {"id": pid, "type": gtype, "title": title, "description": description, "datasource": DS,
         "gridPos": pos,
         "fieldConfig": {"defaults": {"unit": UNITS.get(unit or "", "short"), "decimals": decimals,
                                      **({"custom": custom} if gtype == "timeseries" else {})},
                         "overrides": []},
         "options": ({"reduceOptions": {"calcs": ["lastNotNull"]}, "colorMode": "value", "graphMode": "area"}
                     if gtype == "stat" else
                     {"legend": {"displayMode": "list", "placement": "bottom"}, "tooltip": {"mode": "multi"}}),
         "targets": [{"refId": chr(65 + i), "datasource": DS, "expr": q, "legendFormat": legend(lg),
                      "range": True} for i, (q, lg) in enumerate(queries)]}
    return p


def convert(board: o2.Board, uid: str):
    panels, sql_titles = [], []
    for p in board.panels:
        lay = p["layout"]
        pos = {"x": lay["x"] // 2, "y": lay["y"], "w": max(lay["w"] // 2, 4), "h": max(lay["h"], 4)}
        if p["type"] == "markdown":
            panels.append({"id": len(panels) + 1, "type": "text", "title": "", "gridPos": pos,
                           "options": {"mode": "markdown", "content": p["markdownContent"]}})
        elif p["queryType"] == "promql":
            qs = [(q["query"], q["config"]["promql_legend"]) for q in p["queries"]]
            panels.append(panel(len(panels) + 1, p["title"], p["type"], qs, pos, p["config"]["unit"],
                                p["description"], p["config"]["decimals"]))
        else:
            sql_titles.append(p["title"])
    if sql_titles:
        y = max(pp["gridPos"]["y"] + pp["gridPos"]["h"] for pp in panels) if panels else 0
        panels.append({"id": len(panels) + 1, "type": "text", "title": "Trace and log panels",
                       "gridPos": {"x": 0, "y": y, "w": 24, "h": 4},
                       "options": {"mode": "markdown", "content":
                                   "These panels query traces and logs with SQL, so they live in OpenObserve: "
                                   + ", ".join(f"*{t}*" for t in sql_titles)
                                   + ". Open [OpenObserve dashboards](http://localhost:5080/web/dashboards)."}})
    return dashboard(board.title, uid, board.description, panels)


def dashboard(title, uid, description, panels, variables=None):
    return {"uid": uid, "title": title, "description": description, "tags": ["acme-insights"],
            "timezone": "browser", "schemaVersion": 39, "refresh": "30s",
            "time": {"from": "now-30m", "to": "now"}, "annotations": ANNOTATIONS,
            "templating": {"list": variables or []}, "panels": panels,
            "links": [{"title": "OpenObserve", "url": "http://localhost:5080/web/dashboards", "type": "link",
                       "targetBlank": True},
                      {"title": "Acme dashboards", "type": "dashboards", "tags": ["acme-insights"], "asDropdown": True}]}


def drilldown():
    """The article's dashboard: one row per layer, symptom at the top, cause at the bottom."""
    n = '{k8s_node_name=~"$node"}'
    rows = [
        ("1 · Agent (symptom)", [
            ("Task success (%)", [('100 * sum(rate(acme_agent_tasks{status="success"}[5m])) / '
                                   'sum(rate(acme_agent_tasks[5m]))', "success %")], "metric", "percent"),
            ("P95 task duration by agent", [(o2.p95("acme_agent_task_duration_bucket", "le, agent"), "{agent}")],
             "line", "seconds"),
            ("P95 LLM call as seen by agents vs server",
             [(o2.p95("gen_ai_client_operation_duration_bucket"), "agent-side LLM call"),
              (o2.p95("vllm:e2e_request_latency_seconds_bucket"), "server-side e2e")], "line", "seconds"),
        ]),
        ("2 · Inference (mechanism)", [
            ("Time to first token P95", [(o2.p95("vllm:time_to_first_token_seconds_bucket"), "p95")], "line", "seconds"),
            ("Waiting vs running", [(f"sum(vllm:num_requests_waiting{n})", "waiting"),
                                    (f"sum(vllm:num_requests_running{n})", "running")], "line", None),
            ("KV cache (%)", [(f"100 * max by (k8s_node_name) (vllm:kv_cache_usage_perc{n})", "{k8s_node_name}")],
             "line", "percent"),
        ]),
        ("3 · GPU (confirmation, simulated)", [
            ("GPU memory used (%)", [(f"100 * max by (k8s_node_name) (dcgm_fi_dev_fb_used{n} / "
                                      f"(dcgm_fi_dev_fb_used{n} + dcgm_fi_dev_fb_free{n}))", "{k8s_node_name}")],
             "line", "percent"),
            ("GPU utilisation (%)", [(f"max by (k8s_node_name) (dcgm_fi_dev_gpu_util{n})", "{k8s_node_name}")],
             "line", "percent"),
            ("XID errors", [(f"max by (k8s_node_name) (dcgm_fi_dev_xid_errors{n})", "{k8s_node_name}")],
             "metric", None),
        ]),
        ("4 · Database and network", [
            ("SQL errors per minute", [("60 * sum by (kind) (rate(acme_sql_errors[5m]))", "{kind}")], "bar", None),
            ("Postgres connections", [("sum(postgresql_backends)", "backends")], "line", None),
            ("Injected network delay (ms)", [("max(acme_netem_delay_ms)", "llm-gw delay")], "line", "ms"),
        ]),
        ("5 · Host", [
            ("CPU busy (%)", [('100 * (1 - sum(rate(system_cpu_time{state="idle"}[5m])) / '
                               'sum(rate(system_cpu_time[5m])))', "busy")], "line", "percent"),
            ("Memory by state", [("sum by (state) (system_memory_usage)", "{state}")], "area-stacked", "bytes"),
            ("Probe up (1 = 2xx)", [('max by (http_url) (httpcheck_status{http_status_class="2xx"})', "{http_url}")],
             "line", None),
        ]),
    ]
    panels, y = [], 0
    for row_title, items in rows:
        panels.append({"id": len(panels) + 1, "type": "row", "title": row_title, "collapsed": False,
                       "gridPos": {"x": 0, "y": y, "w": 24, "h": 1}, "panels": []})
        y += 1
        for i, (title, qs, kind, unit) in enumerate(items):
            panels.append(panel(len(panels) + 1, title, kind, qs, {"x": i * 8, "y": y, "w": 8, "h": 7}, unit))
        y += 7
    node_var = {"name": "node", "label": "GPU node", "type": "query", "datasource": DS,
                "query": {"query": "label_values(dcgm_fi_dev_gpu_util, k8s_node_name)", "refId": "node"},
                "definition": "label_values(dcgm_fi_dev_gpu_util, k8s_node_name)",
                "includeAll": True, "multi": True, "allValue": ".*", "refresh": 2,
                "current": {"text": "All", "value": "$__all"}}
    return dashboard("Acme Insights · 0 Full-stack drill-down", "acme-drilldown",
                     "Read top to bottom: symptom, mechanism, confirmation. Red and orange marks are incidents "
                     "and chaos/deploy events from the incident bot.", panels, [node_var])


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    boards = [("acme-drilldown", drilldown())]
    for make in o2.BOARDS:
        if make in (o2.drilldown, o2.kubernetes):  # drill-down is built above; Kubernetes lives in OpenObserve
            continue
        board = make()
        num = board.title.split("·")[1].split()[0]
        if any(p["queryType"] == "promql" for p in board.panels):  # pure SQL boards stay in OpenObserve
            boards.append((f"acme-{num}", convert(board, f"acme-{num}")))
    for uid, d in boards:
        (OUT / f"{uid}.json").write_text(json.dumps(d, indent=2, ensure_ascii=False), encoding="utf-8", newline="\n")
        print(f"wrote {uid}.json  {d['title']}  ({len(d['panels'])} panels)")


if __name__ == "__main__":
    main()
