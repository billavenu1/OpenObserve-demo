"""Incident bot: turns alert webhooks and chaos/deploy events into an incident
record and a timeline, both stored in OpenObserve (streams `incidents` and
`timeline`), draws them as markers on every Acme dashboard in OpenObserve (chaos runs as shaded
ranges, incidents and deploys as lines), and mirrors them to Grafana when GRAFANA_URL is set.

  POST /alert   <- OpenObserve alert destination (template `acme_incident`)
  POST /event   <- scripts/chaos.ps1 and deploys: {"kind","name","action","detail"}
  GET  /incidents

An incident opens on the first firing of an alert and resolves when that alert
has not fired for RESOLVE_AFTER seconds. Time to detect is measured from the
most recent chaos start, which is the ground truth in this lab.
"""
import asyncio
import itertools
import os
import time

import httpx
import uvicorn
from fastapi import FastAPI, Request
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

from acme import o2_annotations as ann
from acme.telemetry import setup

tracer, meter, log = setup("incident-bot")
O2_URL = os.getenv("O2_URL", "http://openobserve-lab:5080")
O2_AUTH = os.getenv("O2_AUTH", "")
GRAFANA_URL = os.getenv("GRAFANA_URL", "")
GRAFANA_AUTH = os.getenv("GRAFANA_AUTH", "")
RESOLVE_AFTER = int(os.getenv("RESOLVE_AFTER", "180"))

app = FastAPI(title="Acme incident bot")
FastAPIInstrumentor.instrument_app(app)
client = httpx.AsyncClient(timeout=10)

incidents: dict[str, dict] = {}      # alert name -> open incident
history: list[dict] = []             # resolved incidents
active_chaos: dict[str, float] = {}  # scenario -> start time
chaos_markers: dict[str, dict] = {}  # scenario -> {dashboard id: annotation id}
_dashboards = {"at": 0.0, "list": []}
seq = itertools.count(1)

opened = meter.create_counter("acme.incidents.opened")
resolved = meter.create_counter("acme.incidents.resolved")
ttd = meter.create_histogram("acme.incidents.time_to_detect", unit="s")
ttr = meter.create_histogram("acme.incidents.time_to_resolve", unit="s")


def parse_meta(description: str) -> dict:
    """Alert descriptions end with 'sev=2;layer=inference;runbook=docs/runbooks/x.md'."""
    meta = {"severity": "sev3", "layer": "unknown", "runbook": ""}
    for part in description.split("|")[-1].split(";"):
        if "=" in part:
            k, v = part.strip().split("=", 1)
            meta[{"sev": "severity"}.get(k, k)] = f"sev{v}" if k == "sev" else v
    return meta


async def ingest(stream: str, record: dict):
    record = {"_timestamp": int(time.time() * 1_000_000), **record}
    if stream == "incidents":
        # Always send both timing fields (-1 = not applicable) so the columns exist in the
        # stream schema from the first incident on, and dashboards can query them.
        for k in ("time_to_detect_s", "time_to_resolve_s"):
            if record.get(k) is None:
                record[k] = -1
    try:
        await client.post(f"{O2_URL}/api/default/{stream}/_json", json=[record],
                          headers={"Authorization": f"Basic {O2_AUTH}"})
    except httpx.HTTPError as e:
        log.error("could not write to OpenObserve stream %s: %s", stream, e)
    # Alert rows on the timeline duplicate the incident annotations, so only chaos and deploys are mirrored.
    if GRAFANA_URL and not (stream == "timeline" and record.get("kind") == "alert"):
        tags = [stream, record.get("kind", ""), record.get("layer", ""), record.get("status", "")]
        try:
            await client.post(f"{GRAFANA_URL}/api/annotations",
                              headers={"Authorization": f"Basic {GRAFANA_AUTH}"},
                              json={"time": record["_timestamp"] // 1000, "tags": [t for t in tags if t],
                                    "text": record.get("summary") or record.get("title", "")})
        except httpx.HTTPError as e:
            log.warning("could not annotate Grafana: %s", e)


def us(t: float) -> int:
    return int(t * 1_000_000)


async def acme_dashboards() -> list:
    """Acme dashboards and their chart panels, refreshed every 2 minutes (re-uploads change ids)."""
    if time.time() - _dashboards["at"] > 120:
        try:
            r = await client.get(f"{O2_URL}/api/default/dashboards", headers={"Authorization": f"Basic {O2_AUTH}"})
            _dashboards.update(at=time.time(), list=ann.acme_dashboards(r.json()))
        except (httpx.HTTPError, ValueError) as e:
            log.warning("could not list dashboards: %s", e)
    return _dashboards["list"]


async def mark(start: float, end: float | None, title: str, text: str, tags: list, existing: dict | None = None):
    """Put a marker on every Acme dashboard, or turn existing markers into ranges ending at `end`.
    Returns {dashboard id: annotation id}."""
    ids, h = {}, {"Authorization": f"Basic {O2_AUTH}"}
    for dash, panels in await acme_dashboards():
        body = ann.marker(us(start), us(end) if end else None, title, text, [t for t in tags if t], panels)
        old = (existing or {}).get(dash)
        try:
            if old:
                body["annotation_id"] = old
                r = await client.put(f"{O2_URL}/api/default/dashboards/{dash}/annotations/{old}", json=body, headers=h)
                if r.status_code < 300:
                    ids[dash] = old
                    continue
            r = await client.post(f"{O2_URL}/api/default/dashboards/{dash}/annotations",
                                  json={"timed_annotations": [body]}, headers=h)
            r.raise_for_status()
            ids[dash] = r.json()[0]["annotation_id"]
        except (httpx.HTTPError, ValueError, KeyError, IndexError) as e:
            log.warning("could not mark dashboard %s: %s", dash, e)
    return ids


@app.post("/event")
async def event(req: Request):
    e = await req.json()
    name, action = e.get("name", "?"), e.get("action", "start")
    summary = f"{e.get('kind', 'event')} {name} {action}: {e.get('detail', '')}".strip(": ")
    tags = [e.get("kind", "event"), e.get("layer", "")]
    if e.get("kind") == "chaos":
        if action == "start":
            active_chaos[name] = time.time()
            chaos_markers[name] = await mark(time.time(), None, f"chaos: {name}", summary, tags)
        else:
            started = active_chaos.pop(name, None)
            if started:
                await mark(started, time.time(), f"chaos: {name}", summary, tags, chaos_markers.pop(name, None))
    else:
        await mark(time.time(), None, f"{e.get('kind', 'event')}: {name} {action}", summary, tags)
    log.warning(summary, extra={"event_kind": e.get("kind"), "scenario": name})
    await ingest("timeline", {"kind": e.get("kind", "event"), "name": name, "action": action,
                              "detail": e.get("detail", ""), "summary": summary, "layer": e.get("layer", "")})
    return {"ok": True, "active_chaos": list(active_chaos)}


@app.post("/alert")
async def alert(req: Request):
    a = await req.json()
    name = a.get("alert_name", "unknown")
    meta = parse_meta(a.get("description", ""))
    now = time.time()
    inc = incidents.get(name)
    if inc:
        inc["last_seen"], inc["firings"] = now, inc["firings"] + 1
        return {"incident": inc["incident_id"], "status": "ongoing"}

    started = max(active_chaos.values(), default=None)
    detect = round(now - started, 1) if started else None
    inc = {"incident_id": f"INC-{next(seq):04d}", "alert": name, "status": "open",
           "severity": meta["severity"], "layer": meta["layer"], "runbook": meta["runbook"],
           "opened_at": now, "last_seen": now, "firings": 1, "value": str(a.get("value", "")),
           "chaos": ",".join(active_chaos) or "none", "time_to_detect_s": detect}
    incidents[name] = inc
    opened.add(1, {"severity": inc["severity"], "layer": inc["layer"]})
    if detect is not None:
        ttd.record(detect, {"layer": inc["layer"]})
    title = f"{inc['incident_id']} {inc['severity']} {name} ({inc['layer']})"
    log.error("incident opened: %s", title, extra={"incident_id": inc["incident_id"], "layer": inc["layer"]})
    inc["_markers"] = await mark(now, None, title, f"opened: {title}", ["incident", inc["layer"], inc["severity"]])
    record = {k: v for k, v in inc.items() if k not in ("opened_at", "last_seen", "_markers")}
    await ingest("incidents", {**record, "title": title, "summary": f"opened: {title}"})
    await ingest("timeline", {"kind": "alert", "name": name, "action": "fired", "layer": inc["layer"],
                              "detail": f"value {inc['value']}", "summary": f"alert fired: {title}",
                              "incident_id": inc["incident_id"]})
    return {"incident": inc["incident_id"], "status": "opened"}


async def resolver():
    while True:
        await asyncio.sleep(30)
        now = time.time()
        for name, inc in list(incidents.items()):
            if now - inc["last_seen"] < RESOLVE_AFTER:
                continue
            inc["status"] = "resolved"
            inc["time_to_resolve_s"] = round(now - inc["opened_at"], 1)
            resolved.add(1, {"severity": inc["severity"], "layer": inc["layer"]})
            ttr.record(inc["time_to_resolve_s"], {"layer": inc["layer"]})
            title = f"{inc['incident_id']} {inc['severity']} {name} ({inc['layer']})"
            log.warning("incident resolved: %s after %ss", title, inc["time_to_resolve_s"])
            inc.pop("_markers", None)  # incidents stay a line at the moment they opened
            record = {k: v for k, v in inc.items() if k not in ("opened_at", "last_seen")}
            await ingest("incidents", {**record, "title": title, "summary": f"resolved: {title}"})
            await ingest("timeline", {"kind": "alert", "name": name, "action": "resolved", "layer": inc["layer"],
                                      "summary": f"resolved: {title}", "incident_id": inc["incident_id"]})
            history.append(incidents.pop(name))


@app.on_event("startup")
async def start():
    asyncio.create_task(resolver())


@app.get("/incidents")
def list_incidents():
    def clean(i):
        return {k: v for k, v in i.items() if k != "_markers"}
    return {"open": [clean(i) for i in incidents.values()], "resolved": history[-50:],
            "active_chaos": list(active_chaos)}


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8095, log_level="warning")
