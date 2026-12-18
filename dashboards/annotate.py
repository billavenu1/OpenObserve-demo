"""Rebuild incident and chaos markers on the OpenObserve dashboards from the `incidents`
and `timeline` streams.

    python dashboards/annotate.py              # last 24 hours
    python dashboards/annotate.py --hours 72

Markers belong to a dashboard id, and `build_dashboards.py --upload` recreates the dashboards,
so it calls this afterwards. The incident bot adds new markers live. Existing markers tagged
`acme` are replaced, so running this twice gives the same result.
"""
import argparse
import pathlib
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "apps"))
from build_dashboards import api  # noqa: E402
from acme import o2_annotations as ann  # noqa: E402


def rows(stream, sql, start_us, end_us):
    body = {"query": {"sql": sql, "start_time": start_us, "end_time": end_us, "from": 0, "size": 5000}}
    try:
        return api("POST", "/_search?type=logs", body).get("hits", [])
    except Exception as e:  # stream may not exist yet
        print(f"  no {stream} rows ({e})")
        return []


def markers(start_us, end_us):
    """(start, end, title, text, tags): chaos runs as ranges; incidents (at opening) and deploys as lines.
    Overlapping incident ranges would cover the charts, so incidents are lines."""
    out, now = [], int(time.time() * 1e6)
    open_inc = {}
    for r in rows("incidents", 'SELECT _timestamp, incident_id, alert, status, title, layer, severity, summary '
                               'FROM "incidents" ORDER BY _timestamp', start_us, end_us):
        key = (r.get("incident_id"), r.get("alert"))
        if r.get("status") == "open":
            open_inc[key] = r
        elif key in open_inc:
            o = open_inc.pop(key)
            out.append((o["_timestamp"], None, o.get("title", ""), r.get("summary", ""),
                        ["incident", o.get("layer", ""), o.get("severity", "")]))
    for o in open_inc.values():  # still open
        out.append((o["_timestamp"], None, o.get("title", ""), o.get("summary", ""),
                    ["incident", o.get("layer", ""), o.get("severity", "")]))
    started = {}
    for r in rows("timeline", "SELECT _timestamp, kind, name, action, layer, summary FROM \"timeline\" "
                              "WHERE kind IN ('chaos', 'deploy') ORDER BY _timestamp", start_us, end_us):
        if r.get("kind") == "chaos":
            if r.get("action") == "start":
                started[r["name"]] = r
            elif r.get("name") in started:
                s = started.pop(r["name"])
                out.append((s["_timestamp"], r["_timestamp"], f"chaos: {r['name']}", s.get("summary", ""),
                            ["chaos", s.get("layer", "")]))
        else:
            out.append((r["_timestamp"], None, f"deploy: {r.get('name')} {r.get('action')}", r.get("summary", ""),
                        ["deploy", r.get("layer", "")]))
    for s in started.values():  # chaos still running
        out.append((s["_timestamp"], None, f"chaos: {s['name']}", s.get("summary", ""), ["chaos", s.get("layer", "")]))
    return [m for m in out if m[0] <= now]


def backfill(hours=24):
    end_us = int(time.time() * 1e6)
    start_us = end_us - hours * 3600 * 1_000_000
    ms = markers(start_us, end_us)
    for dash, panels in ann.acme_dashboards(api("GET", "/dashboards")):
        old = api("GET", f"/dashboards/{dash}/annotations?panels={','.join(panels)}"
                         f"&start_time=0&end_time={end_us + 10**12}")
        old = old.get("value", []) if isinstance(old, dict) else old
        ids = [a["annotation_id"] for a in old if "acme" in (a.get("tags") or [])]
        if ids:
            api("DELETE", f"/dashboards/{dash}/annotations", {"annotation_ids": ids})
        body = [ann.marker(s, e, t, x, [g for g in tags if g], panels) for s, e, t, x, tags in ms]
        for i in range(0, len(body), 200):
            api("POST", f"/dashboards/{dash}/annotations", {"timed_annotations": body[i:i + 200]})
    print(f"markers: {len(ms)} on {len(ann.acme_dashboards(api('GET', '/dashboards')))} dashboards")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--hours", type=int, default=24)
    backfill(ap.parse_args().hours)
