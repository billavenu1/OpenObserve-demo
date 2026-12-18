"""Agent service: three LangGraph graphs (sql-analyst, rag, report).

Each graph node gets its own span; LLM calls follow the OpenTelemetry GenAI
semantic conventions. POST /chaos toggles failure modes for incident demos.
"""
import os
import random
import time
from typing import TypedDict

import psycopg
import uvicorn
from fastapi import FastAPI, HTTPException
from langgraph.graph import END, StateGraph
from openai import OpenAI
from opentelemetry import trace
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.psycopg import PsycopgInstrumentor
from opentelemetry.trace import Status, StatusCode
from pydantic import BaseModel

from acme.telemetry import setup

tracer, meter, log = setup("agents")
PsycopgInstrumentor().instrument(enable_commenter=False)

MODEL = os.getenv("LLM_MODEL", "Qwen/Qwen2.5-1.5B-Instruct")
LLM = OpenAI(base_url=os.getenv("LLM_URL", "http://llm-sim:8000/v1"), api_key="none", max_retries=0, timeout=60)
DB_DSN = os.getenv("DB_DSN", "postgresql://acme:acme@postgres:5432/acme")
PRICE_IN, PRICE_OUT = 0.0005 / 1000, 0.0015 / 1000  # notional USD per token, for the demo only

CHAOS = {"slow_sql": False, "bad_prompt": False}

# ---- metrics -------------------------------------------------------------
tasks = meter.create_counter("acme.agent.tasks", description="Agent tasks by outcome")
task_duration = meter.create_histogram("acme.agent.task.duration", unit="s")
llm_calls_hist = meter.create_histogram("acme.agent.llm_calls_per_task")
tool_calls = meter.create_counter("acme.agent.tool.calls")
cost = meter.create_counter("acme.agent.cost_usd", unit="USD")
handoffs = meter.create_counter("acme.agent.handoffs", description="Tasks handed to a human")
retrieval_score = meter.create_histogram("acme.rag.retrieval.score")
sql_errors = meter.create_counter("acme.sql.errors")
for _kind in ("syntax", "timeout"):  # report zero from the start, so the series and its alert exist before any error
    sql_errors.add(0, {"kind": _kind})
token_usage = meter.create_histogram("gen_ai.client.token.usage", unit="{token}")
op_duration = meter.create_histogram("gen_ai.client.operation.duration", unit="s")


class State(TypedDict, total=False):
    agent: str
    question: str
    sql: str
    rows: list
    docs: list
    answer: str
    llm_calls: int
    attempts: int
    handoff: str


# ---- building blocks -----------------------------------------------------
def chat(state: State, prompt: str, max_tokens: int = 128) -> str:
    """One LLM call with a GenAI 'chat' span and token metrics."""
    agent = state["agent"]
    with tracer.start_as_current_span(f"chat {MODEL}", kind=trace.SpanKind.CLIENT) as span:
        span.set_attribute("gen_ai.operation.name", "chat")
        span.set_attribute("gen_ai.system", "vllm")
        span.set_attribute("gen_ai.request.model", MODEL)
        span.set_attribute("gen_ai.request.max_tokens", max_tokens)
        span.set_attribute("gen_ai.agent.name", agent)
        start = time.perf_counter()
        attrs = {"gen_ai.request.model": MODEL, "gen_ai.operation.name": "chat", "agent": agent}
        try:
            resp = LLM.chat.completions.create(
                model=MODEL, max_tokens=max_tokens,
                messages=[{"role": "system", "content": f"You are the {agent} agent."},
                          {"role": "user", "content": prompt}])
        except Exception as e:
            span.record_exception(e)
            span.set_status(Status(StatusCode.ERROR, type(e).__name__))
            op_duration.record(time.perf_counter() - start, {**attrs, "error.type": type(e).__name__})
            raise
        op_duration.record(time.perf_counter() - start, attrs)
        u = resp.usage
        span.set_attribute("gen_ai.response.model", resp.model)
        span.set_attribute("gen_ai.response.finish_reasons", [c.finish_reason or "stop" for c in resp.choices])
        span.set_attribute("gen_ai.usage.input_tokens", u.prompt_tokens)
        span.set_attribute("gen_ai.usage.output_tokens", u.completion_tokens)
        token_usage.record(u.prompt_tokens, {**attrs, "gen_ai.token.type": "input"})
        token_usage.record(u.completion_tokens, {**attrs, "gen_ai.token.type": "output"})
        cost.add(u.prompt_tokens * PRICE_IN + u.completion_tokens * PRICE_OUT, {"agent": agent, "model": MODEL})
        state["llm_calls"] = state.get("llm_calls", 0) + 1
        return resp.choices[0].message.content or ""


def tool(name: str):
    """Decorator: wrap a tool in an execute_tool span and count its outcome."""
    def wrap(fn):
        def inner(state: State, *a, **kw):
            with tracer.start_as_current_span(f"execute_tool {name}") as span:
                span.set_attribute("gen_ai.operation.name", "execute_tool")
                span.set_attribute("gen_ai.tool.name", name)
                try:
                    out = fn(state, *a, **kw)
                    tool_calls.add(1, {"tool": name, "status": "ok"})
                    return out
                except Exception as e:
                    tool_calls.add(1, {"tool": name, "status": "error"})
                    span.record_exception(e)
                    span.set_status(Status(StatusCode.ERROR, type(e).__name__))
                    raise
        return inner
    return wrap


def node(name: str):
    """Decorator: one span per LangGraph node."""
    def wrap(fn):
        def inner(state: State) -> State:
            with tracer.start_as_current_span(f"graph_node {name}") as span:
                span.set_attribute("langgraph.node", name)
                span.set_attribute("gen_ai.agent.name", state["agent"])
                return fn(state)
        return inner
    return wrap


SQL_TEMPLATES = {
    "region": """SELECT r.name, sum(o.quantity * p.price) AS revenue FROM sales.orders o
                 JOIN sales.regions r ON r.id = o.region_id JOIN sales.products p ON p.id = o.product_id
                 WHERE o.ordered_at > now() - interval '90 days' GROUP BY r.name ORDER BY revenue DESC""",
    "product": """SELECT p.name, sum(o.quantity * p.price) AS revenue FROM sales.orders o
                  JOIN sales.products p ON p.id = o.product_id
                  WHERE o.ordered_at > now() - interval '30 days' GROUP BY p.name ORDER BY revenue DESC LIMIT 10""",
    "trend": """SELECT date_trunc('month', ordered_at) AS month, count(*) FROM sales.orders
                WHERE ordered_at > now() - interval '180 days' GROUP BY 1 ORDER BY 1""",
    "default": "SELECT count(*) FROM sales.orders WHERE ordered_at > now() - interval '30 days'",
}
# Same answer, but forces a full scan on a cast column: the 'slow query' incident.
SLOW_SQL = """SELECT r.name, sum(o.quantity * p.price) FROM sales.orders o
              JOIN sales.regions r ON r.id = o.region_id JOIN sales.products p ON p.id = o.product_id
              WHERE o.ordered_at::date::text LIKE '20%' AND o.quantity + 0 > 0 GROUP BY r.name"""


@tool("run_sql")
def run_sql(state: State, sql: str) -> list:
    with psycopg.connect(DB_DSN, connect_timeout=5) as conn:
        conn.execute("SET statement_timeout = '8s'")
        return conn.execute(sql).fetchmany(50)


@tool("search_docs")
def search_docs(state: State, query: str) -> list:
    with psycopg.connect(DB_DSN, connect_timeout=5) as conn:
        return conn.execute(
            """SELECT title, ts_rank(tsv, replace(plainto_tsquery('english', %s)::text, '&', '|')::tsquery) AS score
               FROM public.docs ORDER BY score DESC LIMIT 3""", (query,)).fetchall()


# ---- sql-analyst graph -----------------------------------------------------
@node("plan")
def sql_plan(state: State) -> State:
    chat(state, f"Plan the analysis for: {state['question']}", 64)
    return state


@node("generate_sql")
def sql_generate(state: State) -> State:
    chat(state, f"Write SQL for: {state['question']}", 96)
    q = state["question"].lower()
    key = next((k for k in ("region", "product", "trend") if k in q), "default")
    sql = SQL_TEMPLATES[key]
    if CHAOS["bad_prompt"] and random.random() < 0.7:
        sql = sql.replace("sum(", "summ(")  # the 'bad deploy': prompt change yields invalid SQL
    if CHAOS["slow_sql"] and key in ("region", "default"):
        sql = SLOW_SQL
    state["sql"] = sql
    return state


@node("execute_sql")
def sql_execute(state: State) -> State:
    state["attempts"] = state.get("attempts", 0) + 1
    try:
        state["rows"] = run_sql(state, state["sql"])
    except psycopg.errors.UndefinedFunction:
        sql_errors.add(1, {"kind": "syntax"})
        state["rows"] = None
    except psycopg.errors.QueryCanceled:
        sql_errors.add(1, {"kind": "timeout"})
        state["rows"] = None
    return state


def sql_next(state: State) -> str:
    if state.get("rows") is not None:
        return "summarize"
    if state["attempts"] < 3:
        log.warning("SQL failed, retrying (attempt %s)", state["attempts"])
        return "generate_sql"
    state["handoff"] = "sql_failed"
    return END


@node("summarize")
def sql_summarize(state: State) -> State:
    state["answer"] = chat(state, f"Summarise these rows: {state['rows'][:5]}", 128)
    return state


def build_sql_graph():
    g = StateGraph(State)
    g.add_node("plan", sql_plan)
    g.add_node("generate_sql", sql_generate)
    g.add_node("execute_sql", sql_execute)
    g.add_node("summarize", sql_summarize)
    g.set_entry_point("plan")
    g.add_edge("plan", "generate_sql")
    g.add_edge("generate_sql", "execute_sql")
    g.add_conditional_edges("execute_sql", sql_next, ["generate_sql", "summarize", END])
    g.add_edge("summarize", END)
    return g.compile()


# ---- rag graph ---------------------------------------------------------------
@node("retrieve")
def rag_retrieve(state: State) -> State:
    docs = search_docs(state, state["question"])
    top = float(docs[0][1]) if docs else 0.0
    retrieval_score.record(top)
    trace.get_current_span().set_attribute("acme.rag.top_score", top)
    state["docs"] = docs
    if top < 0.01:
        state["handoff"] = "no_relevant_docs"
    return state


@node("generate_answer")
def rag_answer(state: State) -> State:
    titles = ", ".join(d[0] for d in state["docs"])
    state["answer"] = chat(state, f"Answer '{state['question']}' using: {titles}", 160)
    return state


def build_rag_graph():
    g = StateGraph(State)
    g.add_node("retrieve", rag_retrieve)
    g.add_node("generate_answer", rag_answer)
    g.set_entry_point("retrieve")
    g.add_conditional_edges("retrieve", lambda s: END if s.get("handoff") else "generate_answer",
                            ["generate_answer", END])
    g.add_edge("generate_answer", END)
    return g.compile()


SQL_GRAPH, RAG_GRAPH = build_sql_graph(), build_rag_graph()


# ---- report graph (supervisor) ---------------------------------------------
@node("gather_numbers")
def report_numbers(state: State) -> State:
    sub = SQL_GRAPH.invoke({"agent": state["agent"], "question": "revenue by region"})
    state["rows"] = sub.get("rows")
    state["llm_calls"] = state.get("llm_calls", 0) + sub.get("llm_calls", 0)
    if sub.get("handoff"):
        state["handoff"] = sub["handoff"]
    return state


@node("gather_context")
def report_context(state: State) -> State:
    sub = RAG_GRAPH.invoke({"agent": state["agent"], "question": "regional targets policy"})
    state["docs"] = sub.get("docs")
    state["llm_calls"] = state.get("llm_calls", 0) + sub.get("llm_calls", 0)
    return state


@node("write_report")
def report_write(state: State) -> State:
    state["answer"] = chat(state, f"Write a short report on {state['rows']} with {state['docs']}", 256)
    return state


def build_report_graph():
    g = StateGraph(State)
    g.add_node("gather_numbers", report_numbers)
    g.add_node("gather_context", report_context)
    g.add_node("write_report", report_write)
    g.set_entry_point("gather_numbers")
    g.add_edge("gather_numbers", "gather_context")
    g.add_conditional_edges("gather_context", lambda s: END if s.get("handoff") else "write_report",
                            ["write_report", END])
    g.add_edge("write_report", END)
    return g.compile()


GRAPHS = {"sql-analyst": SQL_GRAPH, "rag": RAG_GRAPH, "report": build_report_graph()}

# ---- API -------------------------------------------------------------------
app = FastAPI(title="Acme Insights agents")
FastAPIInstrumentor.instrument_app(app)


class Run(BaseModel):
    agent: str
    question: str


@app.post("/run")
def run(body: Run):
    if body.agent not in GRAPHS:
        raise HTTPException(404, "unknown agent")
    start = time.perf_counter()
    with tracer.start_as_current_span(f"invoke_agent {body.agent}") as span:
        span.set_attribute("gen_ai.operation.name", "invoke_agent")
        span.set_attribute("gen_ai.agent.name", body.agent)
        status = "success"
        try:
            out = GRAPHS[body.agent].invoke({"agent": body.agent, "question": body.question})
            if out.get("handoff"):
                status = "handoff"
                handoffs.add(1, {"agent": body.agent, "reason": out["handoff"]})
                log.warning("handing task to a human: %s", out["handoff"], extra={"agent": body.agent})
        except Exception as e:
            status = "error"
            span.record_exception(e)
            span.set_status(Status(StatusCode.ERROR, type(e).__name__))
            log.error("agent %s failed: %s", body.agent, e)
            raise HTTPException(502, f"{type(e).__name__}")
        finally:
            elapsed = time.perf_counter() - start
            tasks.add(1, {"agent": body.agent, "status": status})
            task_duration.record(elapsed, {"agent": body.agent, "status": status})
            span.set_attribute("acme.task.status", status)
        llm_calls_hist.record(out.get("llm_calls", 0), {"agent": body.agent})
        log.info("task finished in %.2fs", elapsed, extra={"agent": body.agent, "status": status})
        return {"agent": body.agent, "status": status, "answer": out.get("answer"), "seconds": round(elapsed, 2)}


@app.post("/chaos")
def chaos(flag: str, on: bool):
    if flag not in CHAOS:
        raise HTTPException(404, f"flags: {list(CHAOS)}")
    CHAOS[flag] = on
    log.warning("chaos flag %s set to %s", flag, on)
    return CHAOS


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8090, log_level="warning")
