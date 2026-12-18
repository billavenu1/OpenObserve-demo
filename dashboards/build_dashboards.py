"""Dashboards as code for the Acme Insights lab (OpenObserve dashboard schema v5).

    python dashboards/build_dashboards.py            # write dashboards/*.json
    python dashboards/build_dashboards.py --upload   # write and (re)create them in OpenObserve

Reads O2_URL, O2_USER, O2_PASSWORD from .env in the repo root.
Trace durations in OpenObserve are microseconds.
"""
import base64
import json
import os
import pathlib
import re
import sys
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "dashboards"
FOLDER = "default"


# ---- panel helpers ---------------------------------------------------------
class Grid:
    """Places panels left to right on OpenObserve's 48-column grid."""

    def __init__(self):
        self.x, self.y, self.row_h, self.i = 0, 0, 0, 0

    def place(self, w, h):
        if self.x + w > 48:
            self.x, self.y, self.row_h = 0, self.y + self.row_h, 0
        self.i += 1
        pos = {"x": self.x, "y": self.y, "w": w, "h": h, "i": self.i}
        self.x += w
        self.row_h = max(self.row_h, h)
        return pos


def _filter():
    return {"filterType": "group", "logicalOperator": "AND", "conditions": []}


def _labels(sql):
    """Readable axis / column labels from the SQL expression behind each alias."""
    out = {}
    parts = re.split(r"\s+AS\s+((?:x_axis|y_axis|breakdown)_\d)\s*,?", sql)
    for expr, alias in zip(parts[0::2], parts[1::2]):
        e = " ".join(expr.split()).removeprefix("SELECT ").strip()
        if "histogram(" in e or e == "_timestamp":
            lab = "Time"
        elif "percentile" in e:
            pct = int(float(re.search(r"0\.(\d+)", e).group(0)) * 100)
            lab = f"P{pct} (ms)"
        elif e.startswith("avg("):
            lab = "Avg (ms)"
        elif e.startswith("max(duration"):
            lab = "Max (ms)"
        elif e.startswith("sum(CASE"):
            lab = "Errors"
        elif e.startswith("count("):
            lab = "Count"
        elif "duration" in e:
            lab = "Duration (ms)"
        elif "db_statement" in e:
            lab = "Statement"
        elif "body" in e:
            lab = "Message"
        else:
            lab = e.replace("gen_ai_", "").replace("service_k8s_", "").replace("_", " ").capitalize()
        out[alias] = lab
    return out


def _axis(alias, label=None):
    return {"label": label or alias, "alias": alias, "column": alias, "color": None,
            "aggregationFunction": None, "sortBy": None, "isDerived": False, "havingConditions": []}


def _config(unit=None, decimals=2, legends=True):
    return {"show_legends": legends, "legends_position": None, "unit": unit, "unit_custom": None,
            "decimals": decimals, "line_thickness": 1.5, "step_value": "0", "top_results_others": False,
            "axis_border_show": False, "label_option": {"rotate": 0}, "show_symbol": False,
            "line_interpolation": "smooth", "legend_width": {"unit": "px"}, "base_map": {"type": "osm"},
            "map_type": {"type": "world"}, "map_view": {"zoom": 1, "lat": 0, "lng": 0},
            "map_symbol_style": {"size": "by Value", "size_by_value": {"min": 1, "max": 100}, "size_fixed": 2},
            "drilldown": [], "mark_line": [], "override_config": [], "connect_nulls": False,
            "no_value_replacement": "", "wrap_table_cells": True, "table_transpose": False,
            "table_dynamic_columns": False, "color": {"mode": "palette-classic-by-series", "fixedColor": ["#53ca53"],
                                                       "seriesBy": "last"}, "trellis": {"layout": None, "num_of_columns": 1}}


class Board:
    def __init__(self, title, description):
        self.title, self.description = title, description
        self.panels, self.grid, self.variables = [], Grid(), []

    def variable(self, name, label, stream, field, stream_type="metrics"):
        """A dropdown filled with the values of `field` in `stream`; PromQL uses it as `=~"$name"`
        (OpenObserve joins several selected values with `|`). Defaults to all values."""
        self.variables.append({
            "type": "query_values", "name": name, "label": label,
            "query_data": {"stream_type": stream_type, "stream": stream, "field": field,
                           "max_record_size": None, "filter": []},
            "value": "", "options": [], "multiSelect": True, "selectAllValueForMultiSelect": "all",
            "hideOnDashboard": False, "escapeSingleQuotes": False})
        return self

    def _panel(self, kind, title, query_type, queries, w, h, unit=None, description="", decimals=2):
        self.panels.append({
            "id": f"Panel_ID{len(self.panels) + 1}", "type": kind, "title": title, "description": description,
            "config": _config(unit, decimals), "queryType": query_type, "queries": queries,
            "layout": self.grid.place(w, h), "htmlContent": "", "markdownContent": "",
        })
        return self

    def promql(self, title, *queries, kind="line", unit=None, w=24, h=9, description="", decimals=2):
        """queries: (promql, legend) pairs. One panel can overlay several queries."""
        qs = [{"query": q, "vrlFunctionQuery": "", "customQuery": True,
               "fields": {"stream": "", "stream_type": "metrics", "x": [], "y": [], "z": [], "breakdown": [],
                          "filter": _filter()},
               "config": {"promql_legend": legend, "layer_type": "scatter", "weight_fixed": 1, "limit": 0,
                          "min": 0, "max": 100, "time_shift": []}} for q, legend in queries]
        return self._panel(kind, title, "promql", qs, w, h, unit, description, decimals)

    def sql(self, title, query, stream, stream_type, x, y, breakdown=(), kind="line", unit=None,
            w=24, h=9, description="", decimals=2):
        """x / y / breakdown: column aliases returned by the SQL query."""
        lab = _labels(query)
        q = {"query": query, "vrlFunctionQuery": "", "customQuery": True,
             "fields": {"stream": stream, "stream_type": stream_type, "x": [_axis(a, lab.get(a)) for a in x],
                        "y": [_axis(a, lab.get(a)) for a in y], "z": [],
                        "breakdown": [_axis(a, lab.get(a)) for a in breakdown],
                        "filter": _filter()},
             "config": {"promql_legend": "", "layer_type": "scatter", "weight_fixed": 1, "limit": 0,
                        "min": 0, "max": 100, "time_shift": []}}
        return self._panel(kind, title, "sql", [q], w, h, unit, description, decimals)

    def markdown(self, text, w=48, h=4):
        self.panels.append({"id": f"Panel_ID{len(self.panels) + 1}", "type": "markdown", "title": "",
                            "description": "", "config": _config(), "queryType": "", "queries": [],
                            "layout": self.grid.place(w, h), "htmlContent": "", "markdownContent": text})
        return self

    def to_json(self):
        return {"version": 5, "title": self.title, "description": self.description, "role": "",
                "owner": "", "tabs": [{"tabId": "default", "name": "Default", "panels": self.panels}],
                "variables": {"list": self.variables, "showDynamicFilters": True},
                "defaultDatetimeDuration": {"type": "relative", "relativeTimePeriod": "30m",
                                            "startTime": 0, "endTime": 0}}


T = '"default"'  # traces stream
L = '"app_logs"'  # logs stream


def p95(bucket, by="le"):
    return f"histogram_quantile(0.95, sum by ({by}) (rate({bucket}[5m])))"


# ---- 1. Service overview ---------------------------------------------------
def overview():
    b = Board("Acme Insights · 1 Service overview",
              "What users feel: task success, latency, cost, handoffs and probes. Start here.")
    b.markdown("**Acme Insights** — agentic data analysis (sql-analyst, rag, report) on a simulated GPU node. "
               "Read top to bottom: symptom first, then drill into Agents, Inference, Compute, Database, Logs, Traces.")
    b.promql("Task success rate (%)",
             ('100 * sum(rate(acme_agent_tasks{status="success"}[5m])) / sum(rate(acme_agent_tasks[5m]))', "success %"),
             kind="metric", unit="percent", w=12, h=7)
    b.promql("Tasks per minute", ("60 * sum(rate(acme_agent_tasks[5m]))", "tasks/min"), kind="metric", w=12, h=7)
    b.promql("P95 task duration (s)", (p95("acme_agent_task_duration_bucket"), "p95"), kind="metric",
             unit="seconds", w=12, h=7)
    b.promql("Notional LLM cost (USD/hour)", ("3600 * sum(rate(acme_agent_cost_usd[5m]))", "USD/h"),
             kind="metric", w=12, h=7, decimals=4,
             description="Made-up token prices, for the demo only.")
    b.promql("Task outcomes per minute, by agent",
             ("60 * sum by (agent, status) (rate(acme_agent_tasks[5m]))", "{agent} · {status}"),
             kind="area-stacked", w=24)
    b.promql("P95 task duration by agent (s)",
             (p95("acme_agent_task_duration_bucket", "le, agent"), "{agent}"), unit="seconds", w=24)
    b.promql("Gateway requests per second by status code",
             ('sum by (http_status_code) (rate(http_server_duration_count{service_name="gateway"}[5m]))',
              "HTTP {http_status_code}"), kind="bar", w=24)
    b.promql("Human handoffs (15 min) by reason",
             ("sum by (agent, reason) (increase(acme_agent_handoffs[15m]))", "{agent} · {reason}"),
             kind="bar", w=24)
    b.promql("Synthetic probe latency (ms)",
             ("max by (http_url) (httpcheck_duration)", "{http_url}"), unit="ms", w=24,
             description="httpcheck receiver in the OTel Collector, every 15 s.")
    b.promql("Probe up (1 = 2xx)",
             ('max by (http_url) (httpcheck_status{http_status_class="2xx"})', "{http_url}"), w=24)
    b.promql("Golden-set eval pass rate (%) by agent", ("min by (agent) (acme_eval_pass_rate)", "{agent}"),
             unit="percent", w=48, description="eval-job asks 8 known questions every 2 minutes.")
    return b


# ---- 2. Agents & LLM calls -------------------------------------------------
def agents():
    b = Board("Acme Insights · 2 Agents and LLM calls",
              "LangGraph graphs, tool calls, tokens and the slowest LLM calls (from traces and GenAI metrics).")
    b.sql("P95 agent run time by agent (ms)",
          f"""SELECT histogram(_timestamp) AS x_axis_1, gen_ai_agent_name AS breakdown_1,
                     approx_percentile_cont(duration, 0.95) / 1000 AS y_axis_1
              FROM {T} WHERE gen_ai_operation_name = 'invoke_agent'
              GROUP BY x_axis_1, breakdown_1 ORDER BY x_axis_1""",
          "default", "traces", ["x_axis_1"], ["y_axis_1"], ["breakdown_1"], unit="ms", w=24)
    b.sql("Average time per LangGraph node (ms)",
          f"""SELECT langgraph_node AS x_axis_1, avg(duration) / 1000 AS y_axis_1,
                     approx_percentile_cont(duration, 0.95) / 1000 AS y_axis_2
              FROM {T} WHERE langgraph_node IS NOT NULL
              GROUP BY x_axis_1 ORDER BY y_axis_2 DESC""",
          "default", "traces", ["x_axis_1"], ["y_axis_1", "y_axis_2"], kind="h-bar", unit="ms", w=24)
    b.promql("Tokens per minute (input vs output)",
             ("60 * sum by (gen_ai_token_type) (rate(gen_ai_client_token_usage_sum[5m]))", "{gen_ai_token_type}"),
             kind="area-stacked", w=16)
    b.promql("P95 LLM call duration (s)",
             (p95("gen_ai_client_operation_duration_bucket"), "p95 chat"), unit="seconds", w=16)
    b.promql("LLM calls per task (avg)",
             ("sum by (agent) (rate(acme_agent_llm_calls_per_task_sum[5m])) / "
              "sum by (agent) (rate(acme_agent_llm_calls_per_task_count[5m]))", "{agent}"), w=16,
             description="Rises when graphs loop: e.g. SQL retries after a bad deploy.")
    b.promql("Tool calls per minute by status",
             ("60 * sum by (tool, status) (rate(acme_agent_tool_calls[5m]))", "{tool} · {status}"),
             kind="bar", w=24)
    b.promql("RAG top retrieval score (median)",
             ("histogram_quantile(0.5, sum by (le) (rate(acme_rag_retrieval_score_bucket[5m])))", "median score"),
             w=24)
    b.sql("Slowest LLM calls (last range)",
          f"""SELECT trace_id AS x_axis_1, gen_ai_agent_name AS x_axis_2, service_k8s_node_name AS x_axis_3,
                     duration / 1000 AS y_axis_1, gen_ai_usage_input_tokens AS y_axis_2,
                     gen_ai_usage_output_tokens AS y_axis_3
              FROM {T} WHERE gen_ai_operation_name = 'chat'
              ORDER BY y_axis_1 DESC LIMIT 20""",
          "default", "traces", ["x_axis_1", "x_axis_2", "x_axis_3"], ["y_axis_1", "y_axis_2", "y_axis_3"],
          kind="table", w=48, h=10)
    return b


# ---- 3. Inference (vLLM) ---------------------------------------------------
def inference():
    b = Board("Acme Insights · 3 Inference (vLLM)",
              "vLLM-compatible server metrics: latency, queue, KV cache and throughput. "
              "Lab uses llm-d-inference-sim, which exposes the same vllm:* metrics.")
    b.promql("Time to first token (s)",
             (p95("vllm:time_to_first_token_seconds_bucket"), "p95"),
             ("histogram_quantile(0.5, sum by (le) (rate(vllm:time_to_first_token_seconds_bucket[5m])))", "p50"),
             unit="seconds", w=16)
    b.promql("Time per output token, P95 (s)", (p95("vllm:time_per_output_token_seconds_bucket"), "p95"),
             unit="seconds", w=16)
    b.promql("Queue time, P95 (s)", (p95("vllm:request_queue_time_seconds_bucket"), "p95 queue"),
             unit="seconds", w=16)
    b.promql("Requests waiting vs running",
             ("sum(vllm:num_requests_waiting)", "waiting"), ("sum(vllm:num_requests_running)", "running"), w=24)
    b.promql("KV cache usage (%)", ("100 * max by (k8s_pod_name) (vllm:kv_cache_usage_perc)", "{k8s_pod_name}"),
             unit="percent", w=24)
    b.promql("Tokens per second",
             ("sum(rate(vllm:generation_tokens_total[1m]))", "generated"),
             ("sum(rate(vllm:prompt_tokens_total[1m]))", "prompt"), kind="area", w=24)
    b.promql("End-to-end request latency, P95 (s)", (p95("vllm:e2e_request_latency_seconds_bucket"), "p95 e2e"),
             unit="seconds", w=24)
    b.promql("Finished requests per second by reason",
             ("sum by (finished_reason) (rate(vllm:request_success_total[5m]))", "{finished_reason}"),
             kind="bar", w=24)
    b.promql("LLM latency: agent-side vs server-side P95 (s)",
             (p95("gen_ai_client_operation_duration_bucket"), "agent-side (incl. network)"),
             (p95("vllm:e2e_request_latency_seconds_bucket"), "server-side e2e"), unit="seconds", w=24,
             description="A gap between the lines is time spent outside the LLM server: network, proxy, DNS.")
    b.promql("Network path: injected delay on llm-gw (ms)", ("max(acme_netem_delay_ms)", "delay"),
             unit="ms", w=48, h=6)
    return b


# ---- 4. Compute ------------------------------------------------------------
def compute():
    b = Board("Acme Insights · 4 Compute (GPU and host)",
              "GPU panels come from a simulated DCGM exporter (simulated=\"true\") driven by the LLM server's "
              "load. Host panels are real hostmetrics from the Podman machine.")
    b.promql("GPU utilisation (%)", ("max by (k8s_node_name) (dcgm_fi_dev_gpu_util)", "{k8s_node_name}"),
             unit="percent", w=16)
    b.promql("GPU memory used (%)",
             ("100 * max by (k8s_node_name) (dcgm_fi_dev_fb_used / (dcgm_fi_dev_fb_used + dcgm_fi_dev_fb_free))",
              "{k8s_node_name}"), unit="percent", w=16)
    b.promql("XID errors (last code)", ("max by (k8s_node_name) (dcgm_fi_dev_xid_errors)", "{k8s_node_name}"),
             kind="metric", w=16)
    b.promql("GPU power (W)", ("max by (k8s_node_name) (dcgm_fi_dev_power_usage)", "{k8s_node_name}"), w=16)
    b.promql("GPU temperature (°C)", ("max by (k8s_node_name) (dcgm_fi_dev_gpu_temp)", "{k8s_node_name}"), w=16)
    b.promql("SM clock (MHz)", ("max by (k8s_node_name) (dcgm_fi_dev_sm_clock)", "{k8s_node_name}"), w=16)
    b.promql("Host CPU busy (%)",
             ('100 * (1 - sum(rate(system_cpu_time{state="idle"}[5m])) / sum(rate(system_cpu_time[5m])))', "busy"),
             unit="percent", w=16)
    b.promql("Host memory by state (bytes)", ("sum by (state) (system_memory_usage)", "{state}"),
             kind="area-stacked", unit="bytes", w=16)
    b.promql("Load average", ("max(system_cpu_load_average_1m)", "1m"), ("max(system_cpu_load_average_5m)", "5m"),
             w=16)
    b.promql("Host network (bytes/s)", ("sum by (direction) (rate(system_network_io[5m]))", "{direction}"),
             unit="bytes", w=24)
    b.promql("Network errors and drops per second",
             ("sum(rate(system_network_errors[5m]))", "errors"), ("sum(rate(system_network_dropped[5m]))", "dropped"),
             w=24)
    return b


# ---- 5. Database -----------------------------------------------------------
def database():
    b = Board("Acme Insights · 5 Database (Postgres)",
              "postgresql receiver metrics plus SQL spans from the agents (psycopg instrumentation).")
    b.promql("Connections (backends)", ("sum(postgresql_backends)", "backends"), w=16)
    b.promql("Commits and rollbacks per second",
             ("sum(rate(postgresql_commits[5m]))", "commits"), ("sum(rate(postgresql_rollbacks[5m]))", "rollbacks"),
             w=16)
    b.promql("Database size (bytes)", ("sum(postgresql_db_size)", "size"), kind="metric", unit="bytes", w=16)
    b.promql("Row operations per second", ("sum by (operation) (rate(postgresql_operations[5m]))", "{operation}"),
             kind="area-stacked", w=24)
    b.promql("Blocks read per second by source", ("sum by (source) (rate(postgresql_blocks_read[5m]))", "{source}"),
             w=24, description="heap_hit vs heap_read shows the buffer cache hit ratio.")
    b.sql("P95 SQL span duration (ms)",
          f"""SELECT histogram(_timestamp) AS x_axis_1, approx_percentile_cont(duration, 0.95) / 1000 AS y_axis_1
              FROM {T} WHERE db_system = 'postgresql' GROUP BY x_axis_1 ORDER BY x_axis_1""",
          "default", "traces", ["x_axis_1"], ["y_axis_1"], unit="ms", w=24)
    b.promql("SQL errors per minute by kind", ("60 * sum by (kind) (rate(acme_sql_errors[5m]))", "{kind}"),
             kind="bar", w=24)
    b.sql("Slowest SQL statements",
          f"""SELECT substr(db_statement, 1, 120) AS x_axis_1, count(*) AS y_axis_1,
                     approx_percentile_cont(duration, 0.95) / 1000 AS y_axis_2, max(duration) / 1000 AS y_axis_3
              FROM {T} WHERE db_system = 'postgresql'
              GROUP BY x_axis_1 ORDER BY y_axis_2 DESC LIMIT 10""",
          "default", "traces", ["x_axis_1"], ["y_axis_1", "y_axis_2", "y_axis_3"], kind="table", w=48, h=10)
    return b


# ---- 6. Logs ---------------------------------------------------------------
def logs():
    b = Board("Acme Insights · 6 Logs",
              "Application logs over OTLP. Every line carries trace_id, so you can jump to its trace.")
    b.sql("Log volume by severity",
          f"""SELECT histogram(_timestamp) AS x_axis_1, severity AS breakdown_1, count(*) AS y_axis_1
              FROM {L} GROUP BY x_axis_1, breakdown_1 ORDER BY x_axis_1""",
          "app_logs", "logs", ["x_axis_1"], ["y_axis_1"], ["breakdown_1"], kind="bar", w=24)
    b.sql("Errors and warnings by service",
          f"""SELECT histogram(_timestamp) AS x_axis_1, service_name AS breakdown_1, count(*) AS y_axis_1
              FROM {L} WHERE severity IN ('ERROR', 'WARN')
              GROUP BY x_axis_1, breakdown_1 ORDER BY x_axis_1""",
          "app_logs", "logs", ["x_axis_1"], ["y_axis_1"], ["breakdown_1"], kind="area-stacked", w=24)
    b.sql("Top error messages",
          f"""SELECT service_name AS x_axis_1, substr(body, 1, 110) AS x_axis_2, count(*) AS y_axis_1
              FROM {L} WHERE severity = 'ERROR'
              GROUP BY x_axis_1, x_axis_2 ORDER BY y_axis_1 DESC LIMIT 10""",
          "app_logs", "logs", ["x_axis_1", "x_axis_2"], ["y_axis_1"], kind="table", w=48, h=8)
    b.sql("Latest warnings and errors (with trace_id)",
          f"""SELECT _timestamp AS x_axis_1, service_name AS x_axis_2, severity AS x_axis_3,
                     substr(body, 1, 120) AS x_axis_4, trace_id AS x_axis_5, count(*) AS y_axis_1
              FROM {L} WHERE severity IN ('ERROR', 'WARN')
              GROUP BY x_axis_1, x_axis_2, x_axis_3, x_axis_4, x_axis_5
              ORDER BY x_axis_1 DESC LIMIT 50""",
          "app_logs", "logs", ["x_axis_1", "x_axis_2", "x_axis_3", "x_axis_4", "x_axis_5"], ["y_axis_1"],
          kind="table", w=48, h=12)
    return b


# ---- 7. Traces -------------------------------------------------------------
def traces():
    b = Board("Acme Insights · 7 Traces (RED by service)",
              "Rate, errors and duration per service and operation, computed from spans.")
    b.sql("Server spans per minute by service",
          f"""SELECT histogram(_timestamp, '1 minute') AS x_axis_1, service_name AS breakdown_1, count(*) AS y_axis_1
              FROM {T} WHERE span_kind = '2' GROUP BY x_axis_1, breakdown_1 ORDER BY x_axis_1""",
          "default", "traces", ["x_axis_1"], ["y_axis_1"], ["breakdown_1"], w=24)
    b.sql("Error spans per minute by service",
          f"""SELECT histogram(_timestamp, '1 minute') AS x_axis_1, service_name AS breakdown_1, count(*) AS y_axis_1
              FROM {T} WHERE span_status = 'ERROR' GROUP BY x_axis_1, breakdown_1 ORDER BY x_axis_1""",
          "default", "traces", ["x_axis_1"], ["y_axis_1"], ["breakdown_1"], kind="bar", w=24)
    b.sql("P95 duration per operation (ms)",
          f"""SELECT service_name AS x_axis_1, operation_name AS x_axis_2, count(*) AS y_axis_1,
                     approx_percentile_cont(duration, 0.95) / 1000 AS y_axis_2,
                     sum(CASE WHEN span_status = 'ERROR' THEN 1 ELSE 0 END) AS y_axis_3
              FROM {T} GROUP BY x_axis_1, x_axis_2 ORDER BY y_axis_2 DESC LIMIT 25""",
          "default", "traces", ["x_axis_1", "x_axis_2"], ["y_axis_1", "y_axis_2", "y_axis_3"],
          kind="table", w=48, h=11)
    b.sql("Recent failed agent runs",
          f"""SELECT _timestamp AS x_axis_1, gen_ai_agent_name AS x_axis_2, status_message AS x_axis_3,
                     trace_id AS x_axis_4, duration / 1000 AS y_axis_1
              FROM {T} WHERE gen_ai_operation_name = 'invoke_agent' AND span_status = 'ERROR'
              ORDER BY x_axis_1 DESC LIMIT 25""",
          "default", "traces", ["x_axis_1", "x_axis_2", "x_axis_3", "x_axis_4"], ["y_axis_1"],
          kind="table", w=48, h=10)
    return b


# ---- 8. Incidents and timeline ------------------------------------------------
def incidents():
    I, TL = '"incidents"', '"timeline"'
    b = Board("Acme Insights · 8 Incidents and timeline",
              "Incidents opened and resolved by the incident bot from OpenObserve alerts, plus chaos and "
              "deploy events. Time to detect is measured from the chaos start (ground truth in this lab).")
    b.sql("Incidents opened",
          f"SELECT count(*) AS y_axis_1 FROM {I} WHERE status = 'open'",
          "incidents", "logs", [], ["y_axis_1"], kind="metric", w=12, h=7, decimals=0)
    b.sql("Still open",
          f"""SELECT count(*) AS y_axis_1 FROM (SELECT incident_id, max(status) AS s FROM {I}
              GROUP BY incident_id) WHERE s = 'open'""",
          "incidents", "logs", [], ["y_axis_1"], kind="metric", w=12, h=7, decimals=0)
    b.sql("Mean time to detect (s)",
          f"SELECT avg(time_to_detect_s) AS y_axis_1 FROM {I} WHERE status = 'open' AND time_to_detect_s >= 0",
          "incidents", "logs", [], ["y_axis_1"], kind="metric", w=12, h=7, decimals=0)
    b.sql("Mean time to resolve (s)",
          f"SELECT avg(time_to_resolve_s) AS y_axis_1 FROM {I} WHERE status = 'resolved' AND time_to_resolve_s >= 0",
          "incidents", "logs", [], ["y_axis_1"], kind="metric", w=12, h=7, decimals=0)
    b.sql("Incidents opened by layer",
          f"""SELECT histogram(_timestamp, '1 minute') AS x_axis_1, layer AS breakdown_1, count(*) AS y_axis_1
              FROM {I} WHERE status = 'open' GROUP BY x_axis_1, breakdown_1 ORDER BY x_axis_1""",
          "incidents", "logs", ["x_axis_1"], ["y_axis_1"], ["breakdown_1"], kind="bar", w=24)
    b.promql("Task success (%) — the symptom, on the same time axis",
             ('100 * sum(rate(acme_agent_tasks{status="success"}[2m])) / sum(rate(acme_agent_tasks[2m]))', "success %"),
             ("sum(vllm:num_requests_waiting)", "LLM requests waiting"), w=24)
    b.sql("Incident register",
          f"""SELECT incident_id AS x_axis_1, max(severity) AS x_axis_2, max(layer) AS x_axis_3, max(alert) AS x_axis_4,
                     max(status) AS x_axis_5, max(chaos) AS x_axis_6, max(runbook) AS x_axis_7,
                     min(_timestamp) AS x_axis_8, CASE WHEN max(time_to_detect_s) >= 0 THEN max(time_to_detect_s) END AS y_axis_1,
                     CASE WHEN max(time_to_resolve_s) >= 0 THEN max(time_to_resolve_s) END AS y_axis_2, max(firings) AS y_axis_3
              FROM {I} GROUP BY x_axis_1 ORDER BY x_axis_8 DESC LIMIT 50""",
          "incidents", "logs", [f"x_axis_{i}" for i in range(1, 9)], ["y_axis_1", "y_axis_2", "y_axis_3"],
          kind="table", w=48, h=10)
    b.sql("Timeline: chaos, deploys and alerts",
          f"""SELECT _timestamp AS x_axis_1, kind AS x_axis_2, layer AS x_axis_3, action AS x_axis_4,
                     summary AS x_axis_5, count(*) AS y_axis_1
              FROM {TL} GROUP BY x_axis_1, x_axis_2, x_axis_3, x_axis_4, x_axis_5
              ORDER BY x_axis_1 DESC LIMIT 100""",
          "timeline", "logs", ["x_axis_1", "x_axis_2", "x_axis_3", "x_axis_4", "x_axis_5"], ["y_axis_1"],
          kind="table", w=48, h=12)
    return b


# ---- 0. Full-stack drill-down ---------------------------------------------
def drilldown():
    """The article's dashboard: one row per layer, symptom at the top, cause at the bottom,
    all filtered to the same node by $node. Incident and chaos markers are drawn by the incident bot."""
    n = 'k8s_node_name=~"$node"'
    b = Board("Acme Insights · 0 Full-stack drill-down",
              "Read top to bottom: symptom, mechanism, confirmation, cause. Pick a node to line every "
              "layer up on the same machine. Shaded ranges are incidents and chaos runs.")
    b.variable("node", "Node", "vllm:num_requests_running", "k8s_node_name")
    b.markdown("**0 · Incidents** — what fired, by layer, and the latest timeline entries.", h=2)
    b.sql("Incidents opened by layer",
          """SELECT histogram(_timestamp, '1 minute') AS x_axis_1, layer AS breakdown_1, count(*) AS y_axis_1
             FROM "incidents" WHERE status = 'open' GROUP BY x_axis_1, breakdown_1 ORDER BY x_axis_1""",
          "incidents", "logs", ["x_axis_1"], ["y_axis_1"], ["breakdown_1"], kind="bar", w=24, h=8)
    b.sql("Timeline (latest)",
          """SELECT _timestamp AS x_axis_1, kind AS x_axis_2, layer AS x_axis_3, substr(summary, 1, 90) AS x_axis_4,
                    count(*) AS y_axis_1
             FROM "timeline" GROUP BY x_axis_1, x_axis_2, x_axis_3, x_axis_4 ORDER BY x_axis_1 DESC LIMIT 20""",
          "timeline", "logs", ["x_axis_1", "x_axis_2", "x_axis_3", "x_axis_4"], ["y_axis_1"], kind="table",
          w=24, h=8)
    b.markdown("**1 · Agent (symptom)** — what users feel.", h=2)
    b.promql("Task success (%)",
             ('100 * sum(rate(acme_agent_tasks{status="success"}[5m])) / sum(rate(acme_agent_tasks[5m]))', "success %"),
             kind="metric", unit="percent", w=16, h=8)
    b.promql("P95 task duration by agent (s)", (p95("acme_agent_task_duration_bucket", "le, agent"), "{agent}"),
             unit="seconds", w=16, h=8)
    b.promql("P95 LLM call: agent side vs server side (s)",
             (p95("gen_ai_client_operation_duration_bucket"), "agent-side LLM call"),
             (p95("vllm:e2e_request_latency_seconds_bucket"), "server-side e2e"), unit="seconds", w=16, h=8)
    b.markdown("**2 · Inference (mechanism)** — is the model server queueing or out of KV cache?", h=2)
    b.promql("Time to first token P95 (s)", (p95("vllm:time_to_first_token_seconds_bucket"), "p95"),
             unit="seconds", w=16, h=8)
    b.promql("Requests waiting vs running", (f"sum(vllm:num_requests_waiting{{{n}}})", "waiting"),
             (f"sum(vllm:num_requests_running{{{n}}})", "running"), w=16, h=8)
    b.promql("KV cache used (%)",
             (f"100 * max by (k8s_node_name) (vllm:kv_cache_usage_perc{{{n}}})", "{k8s_node_name}"),
             unit="percent", w=16, h=8)
    b.markdown("**3 · GPU (confirmation, simulated)** — the same node from the hardware side.", h=2)
    b.promql("GPU memory used (%)",
             (f"100 * max by (k8s_node_name) (dcgm_fi_dev_fb_used{{{n}}} / "
              f"(dcgm_fi_dev_fb_used{{{n}}} + dcgm_fi_dev_fb_free{{{n}}}))", "{k8s_node_name}"),
             unit="percent", w=16, h=8)
    b.promql("GPU utilisation (%)", (f"max by (k8s_node_name) (dcgm_fi_dev_gpu_util{{{n}}})", "{k8s_node_name}"),
             unit="percent", w=16, h=8)
    b.promql("XID error code", (f"max by (k8s_node_name) (dcgm_fi_dev_xid_errors{{{n}}})", "{k8s_node_name}"),
             w=16, h=8)
    b.markdown("**4 · Who else is on this node (cause)** — pods by namespace on the selected node "
               "(Kubernetes lab; the Podman lab has no pods).", h=2)
    b.promql("Pod CPU on the node by namespace (cores)",
             (f"sum by (k8s_node_name, k8s_namespace_name) (k8s_pod_cpu_usage{{{n}}})",
              "{k8s_node_name} · {k8s_namespace_name}"), kind="area-stacked", w=24, h=8)
    b.promql("Pod memory on the node by namespace (bytes)",
             (f"sum by (k8s_node_name, k8s_namespace_name) (k8s_pod_memory_working_set{{{n}}})",
              "{k8s_node_name} · {k8s_namespace_name}"), kind="area-stacked", unit="bytes", w=24, h=8)
    b.markdown("**5 · Database, network and host** — the other places time can go.", h=2)
    b.promql("SQL errors per minute", ("60 * sum by (kind) (rate(acme_sql_errors[5m]))", "{kind}"),
             kind="bar", w=16, h=8)
    b.promql("Postgres reachable (TCP) and connections", ("min(tcpcheck_status)", "reachable"),
             ("sum(postgresql_backends)", "backends"), w=16, h=8)
    b.promql("Network path to the LLM (ms)",
             ('max(httpcheck_duration{http_url=~"http://llm-gw[.:].*"}) - '
              'max(httpcheck_duration{http_url=~"http://llm-sim[.:].*"})', "via llm-gw minus direct"),
             ("max(acme_netem_delay_ms)", "injected delay"), unit="ms", w=16, h=8)
    b.promql("Host CPU busy (%)",
             ('100 * (1 - sum(rate(system_cpu_time{state="idle"}[5m])) / sum(rate(system_cpu_time[5m])))', "busy"),
             unit="percent", w=16, h=8)
    b.promql("Host memory by state (bytes)", ("sum by (state) (system_memory_usage)", "{state}"),
             kind="area-stacked", unit="bytes", w=16, h=8)
    b.promql("Probes up (1 = 2xx)", ('max by (http_url) (httpcheck_status{http_status_class="2xx"})', "{http_url}"),
             w=16, h=8)
    return b


# ---- 9. Kubernetes ---------------------------------------------------------
def kubernetes():
    n = 'k8s_node_name=~"$node"'
    apps = 'k8s_namespace_name=~"acme-.*|loadgen|batch|observability"'
    b = Board("Acme Insights · 9 Kubernetes",
              "Kubernetes lab only: pods, restarts, scheduling, CPU and memory per node and namespace, "
              "events and container logs. From the OTel agent (kubeletstats, filelog) and the cluster "
              "collector (k8s_cluster, k8sobjects).")
    b.variable("node", "Node", "k8s_node_cpu_usage", "k8s_node_name")
    b.promql("Pods running per node", (f"count by (k8s_node_name) (k8s_pod_phase{{{n}}} == 2)", "{k8s_node_name}"),
             w=16, h=8)
    b.promql("Pods not running (pending or failed)",
             (f"count by (k8s_namespace_name) (k8s_pod_phase{{{n}}} != 2 and k8s_pod_phase{{{n}}} != 3)",
              "{k8s_namespace_name}"), kind="bar", w=16, h=8)
    b.promql("Container restarts (app namespaces)",
             (f"max by (k8s_pod_name) (k8s_container_restarts{{{apps}}})", "{k8s_pod_name}"), w=16, h=8)
    b.promql("Node CPU (cores)", (f"max by (k8s_node_name) (k8s_node_cpu_usage{{{n}}})", "{k8s_node_name}"),
             w=24, h=8)
    b.promql("Node memory working set (bytes)",
             (f"max by (k8s_node_name) (k8s_node_memory_working_set{{{n}}})", "{k8s_node_name}"),
             unit="bytes", w=24, h=8)
    b.promql("Pod CPU by namespace (cores)",
             (f"sum by (k8s_node_name, k8s_namespace_name) (k8s_pod_cpu_usage{{{n}}})",
              "{k8s_node_name} · {k8s_namespace_name}"), kind="area-stacked", w=24, h=9)
    b.promql("Top pods by CPU (cores)",
             (f"topk(8, sum by (k8s_namespace_name, k8s_pod_name) (k8s_pod_cpu_usage{{{n}}}))",
              "{k8s_namespace_name}/{k8s_pod_name}"), w=24, h=9)
    b.promql("Pod memory vs limit, agents (bytes)",
             ('max by (k8s_pod_name) (k8s_pod_memory_working_set{k8s_namespace_name="acme-apps"})', "{k8s_pod_name}"),
             ('max(k8s_container_memory_limit{k8s_namespace_name="acme-apps", k8s_container_name="agents"})',
              "agents limit"), unit="bytes", w=24, h=8)
    b.promql("Deployments: available vs desired",
             ("sum by (k8s_deployment_name) (k8s_deployment_available)", "{k8s_deployment_name} available"),
             w=24, h=8)
    b.sql("Warning events per minute by reason",
          """SELECT histogram(_timestamp, '1 minute') AS x_axis_1, body_object_reason AS breakdown_1,
                    count(*) AS y_axis_1
             FROM "k8s_events" WHERE body_object_type = 'Warning'
             GROUP BY x_axis_1, breakdown_1 ORDER BY x_axis_1""",
          "k8s_events", "logs", ["x_axis_1"], ["y_axis_1"], ["breakdown_1"], kind="bar", w=24, h=8)
    b.sql("Container log lines per minute by namespace",
          """SELECT histogram(_timestamp, '1 minute') AS x_axis_1, k8s_namespace_name AS breakdown_1,
                    count(*) AS y_axis_1
             FROM "k8s_logs" GROUP BY x_axis_1, breakdown_1 ORDER BY x_axis_1""",
          "k8s_logs", "logs", ["x_axis_1"], ["y_axis_1"], ["breakdown_1"], kind="area-stacked", w=24, h=8)
    b.sql("Latest warning events",
          """SELECT _timestamp AS x_axis_1, k8s_namespace_name AS x_axis_2, body_object_reason AS x_axis_3,
                    substr(body_object_note, 1, 120) AS x_axis_4, count(*) AS y_axis_1
             FROM "k8s_events" WHERE body_object_type = 'Warning'
             GROUP BY x_axis_1, x_axis_2, x_axis_3, x_axis_4 ORDER BY x_axis_1 DESC LIMIT 30""",
          "k8s_events", "logs", ["x_axis_1", "x_axis_2", "x_axis_3", "x_axis_4"], ["y_axis_1"], kind="table",
          w=48, h=10)
    b.sql("Container log lines with errors",
          """SELECT _timestamp AS x_axis_1, k8s_namespace_name AS x_axis_2, k8s_pod_name AS x_axis_3,
                    substr(body, 1, 120) AS x_axis_4, count(*) AS y_axis_1
             FROM "k8s_logs" WHERE body LIKE '%Error%' OR body LIKE '%Traceback%' OR body LIKE '%Killed%'
             GROUP BY x_axis_1, x_axis_2, x_axis_3, x_axis_4 ORDER BY x_axis_1 DESC LIMIT 30""",
          "k8s_logs", "logs", ["x_axis_1", "x_axis_2", "x_axis_3", "x_axis_4"], ["y_axis_1"], kind="table",
          w=48, h=10)
    return b


BOARDS = [drilldown, overview, agents, inference, compute, database, logs, traces, incidents, kubernetes]


# ---- upload ----------------------------------------------------------------
def env():
    """.env values, overridable from the environment (e.g. O2_URL=http://localhost:5081 for the k8s lab)."""
    vals = dict(line.strip().split("=", 1) for line in (ROOT / ".env").read_text().splitlines() if "=" in line)
    return {**vals, **{k: os.environ[k] for k in ("O2_URL", "O2_USER", "O2_PASSWORD") if k in os.environ}}


def api(method, path, body=None):
    e = env()
    auth = base64.b64encode(f"{e['O2_USER']}:{e['O2_PASSWORD']}".encode()).decode()
    req = urllib.request.Request(f"{e['O2_URL']}/api/default{path}", method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": f"Basic {auth}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req) as r:
        raw = r.read()
        return json.loads(raw) if raw else {}


def main():
    upload = "--upload" in sys.argv
    existing = {}
    if upload:
        for d in api("GET", "/dashboards").get("dashboards", []):
            existing.setdefault(d["title"], []).append(d["dashboard_id"])
    for make in BOARDS:
        board = make().to_json()
        path = OUT / (board["title"].split("·")[1].strip().lower().replace(" ", "-").replace("(", "")
                      .replace(")", "") + ".json")
        path.write_text(json.dumps(board, indent=2, ensure_ascii=False), encoding="utf-8", newline="\n")
        if upload:
            for old in existing.get(board["title"], []):
                api("DELETE", f"/dashboards/{old}")
            api("POST", f"/dashboards?folder={FOLDER}", board)
            print(f"uploaded {board['title']} ({len(board['tabs'][0]['panels'])} panels)")
        else:
            print(f"wrote {path.name}")
    if upload:  # new dashboard ids: put the incident and chaos markers back
        import annotate
        annotate.backfill()


if __name__ == "__main__":
    main()
