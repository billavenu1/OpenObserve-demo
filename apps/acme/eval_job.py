"""Golden-set evaluation: every EVAL_EVERY seconds, ask known questions and check
the right agent answered successfully with a non-empty answer.
Publishes acme.eval.pass_rate (0-100) per agent: the quality signal on the dashboards.
"""
import os
import time

import httpx
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
from opentelemetry.metrics import Observation

from acme.telemetry import setup

tracer, meter, log = setup("eval-job")
HTTPXClientInstrumentor().instrument()
GATEWAY = os.getenv("GATEWAY_URL", "http://gateway:8080")
EVERY = int(os.getenv("EVAL_EVERY", "120"))

GOLDEN = [
    ("What was revenue by region last quarter?", "sql-analyst"),
    ("Top products by revenue this month", "sql-analyst"),
    ("Show the monthly order trend", "sql-analyst"),
    ("How many orders did we get?", "sql-analyst"),
    ("What is the refund policy?", "rag"),
    ("What are the discount rules?", "rag"),
    ("How do we define churn?", "rag"),
    ("Write a report on regional performance", "report"),
]
latest: dict[str, float] = {}
meter.create_observable_gauge(
    "acme.eval.pass_rate", unit="%", description="Golden-set pass rate",
    callbacks=[lambda _options: [Observation(v, {"agent": a}) for a, v in latest.items()]])


def run_once(client: httpx.Client):
    results: dict[str, list[bool]] = {}
    with tracer.start_as_current_span("eval golden-set"):
        for question, agent in GOLDEN:
            ok = False
            try:
                r = client.post(f"{GATEWAY}/ask", json={"question": question, "tenant": "eval"})
                body = r.json() if r.status_code == 200 else {}
                ok = body.get("agent") == agent and body.get("status") == "success" and bool(body.get("answer"))
            except httpx.HTTPError as e:
                log.warning("eval request failed: %s", e)
            results.setdefault(agent, []).append(ok)
    for agent, oks in results.items():
        latest[agent] = 100.0 * sum(oks) / len(oks)
    log.info("eval pass rate %s", {a: round(v) for a, v in latest.items()})


def main():
    with httpx.Client(timeout=120) as client:
        while True:
            run_once(client)
            time.sleep(EVERY)


if __name__ == "__main__":
    main()
