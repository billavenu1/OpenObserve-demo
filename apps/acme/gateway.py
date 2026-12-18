"""Public API of Acme Insights. Routes each question to an agent."""
import os
import random

import httpx
import uvicorn
from fastapi import FastAPI, HTTPException
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
from pydantic import BaseModel

from acme.telemetry import setup

tracer, meter, log = setup("gateway")
AGENTS_URL = os.getenv("AGENTS_URL", "http://agents:8090")

app = FastAPI(title="Acme Insights gateway")
FastAPIInstrumentor.instrument_app(app)
HTTPXClientInstrumentor().instrument()
client = httpx.AsyncClient(timeout=60)

requests_by_tenant = meter.create_counter("acme.gateway.requests", description="Questions received")


class Ask(BaseModel):
    question: str
    tenant: str = "tenant-a"
    agent: str | None = None


def route(question: str) -> str:
    q = question.lower()
    if "report" in q:
        return "report"
    if any(w in q for w in ("policy", "rule", "churn", "what is", "define", "definition")):
        return "rag"
    return "sql-analyst"


@app.post("/ask")
async def ask(body: Ask):
    agent = body.agent or route(body.question)
    tier = "enterprise" if body.tenant.endswith(("a", "b")) else "standard"
    requests_by_tenant.add(1, {"agent": agent, "tier": tier})
    log.info("routing question", extra={"agent": agent, "tenant": body.tenant})
    try:
        r = await client.post(f"{AGENTS_URL}/run", json={"agent": agent, "question": body.question})
    except httpx.HTTPError as e:
        log.error("agent-service unreachable: %s", e)
        raise HTTPException(503, "agent service unavailable")
    if r.status_code >= 400:
        log.warning("agent %s failed with %s", agent, r.status_code)
        raise HTTPException(r.status_code, r.json().get("detail", "agent error"))
    return r.json()


@app.get("/healthz")
def healthz():
    return {"ok": True, "jitter": random.random()}


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8080, log_level="warning")
