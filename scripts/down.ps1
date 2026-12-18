# Stops and removes the lab containers. Keeps the OpenObserve and Grafana data volumes.
$names = "loadgen", "eval-job", "reindex-job", "incident-bot", "gateway", "agents", "otel-collector", "fake-dcgm",
         "llm-gw", "llm-sim", "postgres", "grafana", "openobserve-lab"
foreach ($c in $names) {
  podman container exists $c
  if ($?) { podman rm -f $c | Out-Null; Write-Host "removed $c" }
}
