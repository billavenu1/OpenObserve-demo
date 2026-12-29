"""Nightly re-index batch job: re-embeds and re-summarises the docs table by
calling the LLM with long generations at high concurrency. It is the
'noisy neighbour' in the article's incident: its requests fill the LLM server's slots
and KV cache, so interactive agent calls queue behind it. Where its pod runs does not matter.
"""
import asyncio
import os
import random
import time

from openai import AsyncOpenAI

from acme.telemetry import setup

tracer, meter, log = setup("reindex-job")
LLM = AsyncOpenAI(base_url=os.getenv("LLM_URL", "http://llm-sim:8000/v1"), api_key="none", max_retries=0)
MODEL = os.getenv("LLM_MODEL", "Qwen/Qwen2.5-1.5B-Instruct")
CONCURRENCY = int(os.getenv("CONCURRENCY", "12"))
DURATION = int(os.getenv("DURATION", "600"))
batches = meter.create_counter("acme.reindex.documents")
WORDS = ["revenue", "region", "policy", "refund", "order", "customer", "target", "discount", "churn", "support"]


async def worker(i: int, until: float):
    while time.time() < until:
        with tracer.start_as_current_span("reindex document") as span:
            span.set_attribute("acme.worker", i)
            try:
                # each document is different, so the server cannot share KV blocks between requests
                doc = " ".join(random.choice(WORDS) + str(random.randint(0, 9999)) for _ in range(700))
                await LLM.chat.completions.create(
                    model=MODEL, max_tokens=900,
                    messages=[{"role": "user", "content": f"Summarise and re-chunk this document: {doc}"}])
                batches.add(1, {"status": "ok"})
            except Exception as e:  # keep the batch going, like a real job would
                batches.add(1, {"status": "error"})
                span.record_exception(e)
                await asyncio.sleep(1)


async def main():
    log.warning("reindex job started: concurrency=%s duration=%ss", CONCURRENCY, DURATION)
    until = time.time() + DURATION
    await asyncio.gather(*(worker(i, until) for i in range(CONCURRENCY)))
    log.warning("reindex job finished")


if __name__ == "__main__":
    asyncio.run(main())
