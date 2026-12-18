"""llm-gw: a tiny TCP proxy in front of the LLM server (think: a mesh sidecar or
API gateway). It forwards traffic unchanged unless a delay is set, which is how
the 'network latency' incident is injected without root or tc.

  PUT  http://llm-gw:9100/delay?ms=400   add 400 ms to every request (each direction)
  GET  http://llm-gw:9100/delay
Listens on :8000 and forwards to UPSTREAM (llm-sim:8000).
"""
import asyncio
import os

from prometheus_client import Counter, Gauge, start_http_server

UP_HOST, UP_PORT = os.getenv("UPSTREAM", "llm-sim:8000").split(":")
state = {"ms": 0}
delay_g = Gauge("acme_netem_delay_ms", "Injected one-way delay (ms)")
conns = Counter("acme_netem_connections_total", "Connections proxied")
bytes_c = Counter("acme_netem_bytes_total", "Bytes proxied", ["direction"])


async def pipe(reader, writer, direction):
    try:
        while data := await reader.read(65536):
            if state["ms"]:  # per read, so keep-alive connections are delayed too
                await asyncio.sleep(state["ms"] / 1000)
            bytes_c.labels(direction).inc(len(data))
            writer.write(data)
            await writer.drain()
    except (ConnectionError, asyncio.IncompleteReadError):
        pass
    finally:
        writer.close()


async def handle(client_r, client_w):
    conns.inc()
    try:
        up_r, up_w = await asyncio.open_connection(UP_HOST, int(UP_PORT))
    except OSError:
        client_w.close()
        return
    await asyncio.gather(pipe(client_r, up_w, "request"), pipe(up_r, client_w, "response"))


async def control(reader, writer):
    head = (await reader.read(4096)).decode(errors="ignore").split("\r\n")[0]
    if head.startswith("PUT") and "ms=" in head:
        state["ms"] = int(head.split("ms=")[1].split()[0].split("&")[0])
        delay_g.set(state["ms"])
    writer.write(f"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n\r\n{{\"delay_ms\": {state['ms']}}}".encode())
    await writer.drain()
    writer.close()


async def main():
    start_http_server(9101)  # metrics
    await asyncio.start_server(control, "0.0.0.0", 9100)
    server = await asyncio.start_server(handle, "0.0.0.0", 8000)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
