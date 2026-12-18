"""Runs every panel query in dashboards/*.json against OpenObserve and reports
panels that error or return no data for the last 30 minutes.

    python dashboards/check_dashboards.py
"""
import json
import pathlib
import time
import urllib.error
import urllib.parse

from build_dashboards import OUT, api


def check(panel):
    end = int(time.time() * 1_000_000)
    start = end - 30 * 60 * 1_000_000
    results = []
    for q in panel["queries"]:
        if panel["queryType"] == "promql":
            qs = urllib.parse.urlencode({"query": q["query"].replace("$node", ".*"), "start": start // 1_000_000,
                                         "end": end // 1_000_000, "step": "60"})
            r = api("GET", f"/prometheus/api/v1/query_range?{qs}")
            results.append(len(r.get("data", {}).get("result", [])))
        else:
            stream_type = q["fields"]["stream_type"]
            r = api("POST", f"/_search?type={stream_type}",
                    {"query": {"sql": q["query"], "start_time": start, "end_time": end, "from": 0, "size": 100}})
            results.append(len(r.get("hits", [])))
    return results


def main():
    bad = 0
    for path in sorted(OUT.glob("*.json")):
        board = json.loads(path.read_text(encoding="utf-8"))
        print(f"\n{board['title']}")
        for p in board["tabs"][0]["panels"]:
            if p["type"] == "markdown":
                continue
            try:
                counts = check(p)
                status = "ok   " if all(counts) else "EMPTY"
            except urllib.error.HTTPError as e:
                counts, status = e.read().decode()[:160], "ERROR"
            bad += status != "ok   "
            print(f"  {status} {p['title']}  {counts}")
    print(f"\n{bad} panel(s) need attention")


if __name__ == "__main__":
    main()
