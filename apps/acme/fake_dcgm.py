"""Simulated NVIDIA DCGM exporter for machines without a GPU.

Reads the LLM server's own load (running/waiting requests, KV cache) and turns
it into GPU metrics with DCGM's real names, so dashboards and queries are the
same as on a real GPU node. Every series carries simulated="true".
"""
import os
import random
import re
import time

import httpx
from prometheus_client import Gauge, start_http_server

LLM_METRICS = os.getenv("LLM_METRICS_URL", "http://llm-sim:8000/metrics")
NODE = os.getenv("NODE_NAME", "gpu-node-1")
LABELS = {"gpu": "0", "UUID": "GPU-sim-0000-0001", "modelName": "Simulated GPU 24GB",
          "Hostname": NODE, "k8s_node_name": NODE, "simulated": "true"}
TOTAL_MIB = 24576
MODEL_MIB = 3800  # weights of a ~1.5B model in fp16

g = {n: Gauge(n, d, list(LABELS)) for n, d in {
    "DCGM_FI_DEV_GPU_UTIL": "GPU utilization (%)",
    "DCGM_FI_DEV_MEM_COPY_UTIL": "Memory copy utilization (%)",
    "DCGM_FI_DEV_FB_USED": "Framebuffer memory used (MiB)",
    "DCGM_FI_DEV_FB_FREE": "Framebuffer memory free (MiB)",
    "DCGM_FI_DEV_POWER_USAGE": "Power draw (W)",
    "DCGM_FI_DEV_GPU_TEMP": "GPU temperature (C)",
    "DCGM_FI_DEV_SM_CLOCK": "SM clock (MHz)",
    "DCGM_FI_DEV_XID_ERRORS": "Last XID error",
}.items()}


def read_llm() -> dict:
    try:
        text = httpx.get(LLM_METRICS, timeout=2).text
    except httpx.HTTPError:
        return {}
    out = {}
    for name in ("num_requests_running", "num_requests_waiting", "kv_cache_usage_perc", "gpu_cache_usage_perc"):
        vals = [float(v) for v in re.findall(rf"^vllm:{name}(?:{{[^}}]*}})? ([0-9.eE+-]+)$", text, re.M)]
        if vals:
            out[name] = sum(vals)
    return out


def main():
    start_http_server(9400)
    temp, power = 40.0, 70.0
    while True:
        m = read_llm()
        running, waiting = m.get("num_requests_running", 0), m.get("num_requests_waiting", 0)
        kv = m.get("kv_cache_usage_perc", m.get("gpu_cache_usage_perc", 0))
        kv = kv / 100 if kv > 1 else kv
        util = min(100.0, running * 22 + waiting * 3 + random.uniform(0, 4))
        # vLLM pre-allocates the KV cache up to --gpu-memory-utilization (~0.97 here)
        used = MODEL_MIB + kv * (TOTAL_MIB * 0.97 - MODEL_MIB) + random.uniform(0, 64)
        power += ((70 + util * 2.3) - power) * 0.3   # power and temperature lag behind load
        temp += ((38 + util * 0.42) - temp) * 0.1
        xid = 79 if os.path.exists("/tmp/inject_xid") else 0
        values = {"DCGM_FI_DEV_GPU_UTIL": util, "DCGM_FI_DEV_MEM_COPY_UTIL": util * 0.6,
                  "DCGM_FI_DEV_FB_USED": used, "DCGM_FI_DEV_FB_FREE": TOTAL_MIB - used,
                  "DCGM_FI_DEV_POWER_USAGE": power, "DCGM_FI_DEV_GPU_TEMP": temp,
                  "DCGM_FI_DEV_SM_CLOCK": 1410 if util > 5 else 210, "DCGM_FI_DEV_XID_ERRORS": xid}
        for name, v in values.items():
            g[name].labels(**LABELS).set(round(v, 2))
        time.sleep(5)


if __name__ == "__main__":
    main()
