"""Synthetic users: a steady mix of questions with a burst every few minutes."""
import asyncio
import os
import random
import time

import httpx
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor

from acme.telemetry import setup

tracer, meter, log = setup("loadgen")
HTTPXClientInstrumentor().instrument()  # starts the trace and sends traceparent

GATEWAY = os.getenv("GATEWAY_URL", "http://gateway:8080")
BASE_RPS = float(os.getenv("BASE_RPS", "0.7"))
BURST_EVERY, BURST_FOR, BURST_X = 300, 60, 6

QUESTIONS = [
    *["What was revenue by region last quarter?"] * 3,
    *["Top products by revenue this month"] * 2,
    "Show the monthly order trend",
    "How many orders did we get?",
    "What is the refund policy?",
    "What are the discount rules?",
    "How do we define churn?",
    "What is the moon made of?",           # no relevant docs -> human handoff
    "Write a report on regional performance",
]
TENANTS = ["tenant-a", "tenant-b", "tenant-c", "tenant-d"]


async def one(client: httpx.AsyncClient):
    try:
        r = await client.post(f"{GATEWAY}/ask", json={"question": random.choice(QUESTIONS),
                                                       "tenant": random.choice(TENANTS)})
        if r.status_code >= 400:
            log.warning("request failed: %s", r.status_code)
    except httpx.HTTPError as e:
        log.error("gateway error: %s", e)


async def main():
    t0 = time.time()
    async with httpx.AsyncClient(timeout=90) as client:
        while True:
            burst = (time.time() - t0) % BURST_EVERY < BURST_FOR
            rps = BASE_RPS * (BURST_X if burst else 1)
            asyncio.create_task(one(client))
            await asyncio.sleep(random.expovariate(rps))


if __name__ == "__main__":
    asyncio.run(main())
