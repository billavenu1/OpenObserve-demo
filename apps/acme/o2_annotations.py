"""Incident and chaos markers on OpenObserve dashboards (dashboard "timed annotations").

OpenObserve stores annotations per dashboard and per panel:

    POST   /api/{org}/dashboards/{id}/annotations          {"timed_annotations": [...]}
    PUT    /api/{org}/dashboards/{id}/annotations/{ann_id}
    GET    /api/{org}/dashboards/{id}/annotations?panels=a,b&start_time=..&end_time=..
    DELETE /api/{org}/dashboards/{id}/annotations          {"annotation_ids": [...]}

Times are microseconds. A marker with an end_time is drawn as a shaded range: used for chaos
runs. Incidents and deploys are lines (no end_time), so the charts stay readable.
Used live by the incident bot and by dashboards/annotate.py to rebuild markers after the
dashboards are re-uploaded (re-uploading gives them new ids, and markers belong to an id).
"""
import uuid

PREFIX = "Acme Insights ·"
CHART_TYPES = {"line", "area", "area-stacked", "bar"}


def chart_panels(dashboard: dict) -> list[str]:
    """Ids of panels with a time x-axis: every PromQL chart, and SQL charts whose x is time."""
    ids = []
    for tab in dashboard.get("tabs", []):
        for p in tab.get("panels", []):
            if p.get("type") not in CHART_TYPES:
                continue
            if p.get("queryType") == "promql":
                ids.append(p["id"])
            else:
                xs = [x for q in p.get("queries", []) for x in q.get("fields", {}).get("x", [])]
                if xs and xs[0].get("label") == "Time":
                    ids.append(p["id"])
    return ids


def acme_dashboards(listing: dict) -> list[tuple[str, list[str]]]:
    """(dashboard id, chart panel ids) for every Acme dashboard in a GET /dashboards response."""
    out = []
    for d in listing.get("dashboards", []):
        body = d.get("v5") or {}
        if (d.get("title") or body.get("title", "")).startswith(PREFIX):
            panels = chart_panels(body)
            if panels:
                out.append((d["dashboard_id"], panels))
    return out


def marker(start_us: int, end_us: int | None, title: str, text: str, tags: list[str], panels: list[str]) -> dict:
    return {"annotation_id": str(uuid.uuid4()), "start_time": int(start_us),
            "end_time": int(end_us) if end_us else None, "title": title, "text": text,
            "tags": ["acme", *tags], "panels": panels}
