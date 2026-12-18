# Starts the Acme Insights lab on rootless Podman.
# Usage: ./scripts/up.ps1  (from the repo root; reads .env)
#        ./scripts/up.ps1 -Only agents,gateway   (restart just those containers)
#        ./scripts/up.ps1 -Grafana               (also start the optional Grafana)
param([string[]]$Only, [switch]$Grafana)
$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot -Parent
$envs = Get-Content "$root/.env" | ConvertFrom-StringData
function B64($s) { [Convert]::ToBase64String([Text.Encoding]::ASCII.GetBytes($s)) }
$o2auth = B64 "$($envs.O2_USER):$($envs.O2_PASSWORD)"
$gfauth = B64 "$($envs.GRAFANA_USER):$($envs.GRAFANA_PASSWORD)"
$img = "localhost/acme-app:dev"
$images = [ordered]@{   # pinned: the versions the lab was tested with
  openobserve = "public.ecr.aws/zinclabs/openobserve:v1.0.4"
  postgres    = "docker.io/pgvector/pgvector:1.0.0-pg17-bookworm"
  llmsim      = "ghcr.io/llm-d/llm-d-inference-sim:v0.11.2"
  otel        = "docker.io/otel/opentelemetry-collector-contrib:0.156.0"
}
$local = @{ $img = "podman build -t $img -f apps/Containerfile apps" }
if ($Grafana) { $local["localhost/acme-grafana:dev"] = "podman build -t localhost/acme-grafana:dev -f grafana/Containerfile grafana" }
foreach ($i in $local.Keys) {
  podman image exists $i
  if ($LASTEXITCODE -ne 0) { throw "image $i is missing. Build it first: $($local[$i])" }
}
# Pull quietly before starting anything. Podman reports pull progress on stderr, which Windows
# PowerShell 5.1 turns into a terminating error when the output is captured (for example `*> up.log`).
foreach ($i in $images.Values) {
  podman image exists $i
  if ($LASTEXITCODE -ne 0) {
    Write-Host "pulling $i"
    podman pull -q $i | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "could not pull $i" }
  }
}

podman network exists acme-net; if (-not $?) { podman network create acme-net | Out-Null }
foreach ($v in @("o2-lab-data") + @(if ($Grafana) { "grafana-data" })) { podman volume exists $v; if (-not $?) { podman volume create $v | Out-Null } }

function Start-Lab($name, [string[]]$runArgs) {
  if ($Only -and $name -notin $Only) { return }
  podman container exists $name
  if ($?) { podman rm -f $name | Out-Null }
  podman run -d --name $name --network acme-net --restart unless-stopped @runArgs | Out-Null
  if ($LASTEXITCODE -ne 0) { throw "could not start $name" }
  Write-Host "started $name"
}
function App($name, $module, $node, [string[]]$extra) {
  Start-Lab $name (@("-e", "OTEL_SERVICE_NAME=$name", "-e", "OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-collector:4318",
    "-e", "OTEL_RESOURCE_ATTRIBUTES=k8s.node.name=$node,k8s.pod.name=$name-0,k8s.namespace.name=acme-apps") +
    $extra + @($img, "python", "-m", "acme.$module"))
}

# ---- storage and dashboards -------------------------------------------------
Start-Lab openobserve-lab @("-p", "5080:5080", "-v", "o2-lab-data:/data", "-e", "ZO_DATA_DIR=/data",
  "-e", "ZO_TELEMETRY=false",
  # Lab only: alert webhooks go to the incident bot on a private container IP, which the SSRF guard blocks.
  "-e", "ZO_SKIP_SSRF_CHECKS=true", "-e", "ZO_ROOT_USER_EMAIL=$($envs.O2_USER)",
  "-e", "ZO_ROOT_USER_PASSWORD=$($envs.O2_PASSWORD)", $images.openobserve)
if ($Grafana) {
Start-Lab grafana @("-p", "3000:3000", "-v", "grafana-data:/var/lib/grafana",
  "-v", "$root/grafana/provisioning:/etc/grafana/provisioning:ro",
  "-v", "$root/grafana/dashboards:/var/lib/grafana/dashboards:ro",
  "-e", "GF_SECURITY_ADMIN_USER=$($envs.GRAFANA_USER)", "-e", "GF_SECURITY_ADMIN_PASSWORD=$($envs.GRAFANA_PASSWORD)",
  "-e", "GF_ANALYTICS_REPORTING_ENABLED=false", "-e", "GF_ANALYTICS_CHECK_FOR_UPDATES=false",
  "-e", "GF_ANALYTICS_CHECK_FOR_PLUGIN_UPDATES=false", "-e", "GF_NEWS_NEWS_FEED_ENABLED=false",
  "-e", "GF_DASHBOARDS_DEFAULT_HOME_DASHBOARD_PATH=/var/lib/grafana/dashboards/acme-drilldown.json",
  "-e", "O2_URL=http://openobserve-lab:5080", "-e", "O2_USER=$($envs.O2_USER)", "-e", "O2_PASSWORD=$($envs.O2_PASSWORD)",
  "localhost/acme-grafana:dev")
}

# ---- data layer ---------------------------------------------------------------
Start-Lab postgres @("-p", "127.0.0.1:5433:5432", "-e", "POSTGRES_USER=acme", "-e", "POSTGRES_PASSWORD=acme",
  "-e", "POSTGRES_DB=acme", "-v", "$root/db/seed.sql:/docker-entrypoint-initdb.d/seed.sql:ro",
  $images.postgres, "postgres", "-c", "shared_preload_libraries=pg_stat_statements")

# ---- inference: vLLM-compatible simulator (real vllm:* metrics, no GPU) -------------
Start-Lab llm-sim @("-p", "8000:8000", "-e", "POD_IP=127.0.0.1", $images.llmsim,
  "--model", "Qwen/Qwen2.5-1.5B-Instruct", "--port", "8000", "--mode", "random",
  "--max-num-seqs", "8", "--enable-kvcache", "--kv-cache-size", "384", "--max-model-len", "3072",
  "--time-to-first-token", "250ms", "--time-to-first-token-std-dev", "70ms",
  "--inter-token-latency", "12ms", "--inter-token-latency-std-dev", "3ms",
  "--failure-injection-rate", "1", "--failure-types", "server_error")
App llm-gw netem app-node-1 @("-e", "UPSTREAM=llm-sim:8000")
App fake-dcgm fake_dcgm gpu-node-1 @("-e", "NODE_NAME=gpu-node-1")

# ---- telemetry pipeline -------------------------------------------------------------
Start-Lab otel-collector @("-p", "4317:4317", "-p", "4318:4318", "-e", "O2_AUTH=$o2auth",
  "-v", "$root/otel/collector.yaml:/etc/otelcol/config.yaml:ro",
  $images.otel, "--config=/etc/otelcol/config.yaml")

# ---- the service ------------------------------------------------------------------------
App agents agents app-node-1 @("-e", "LLM_URL=http://llm-gw:8000/v1")
App gateway gateway app-node-1 @("-p", "8080:8080")
$gfEnv = if ($Grafana) { @("-e", "GRAFANA_URL=http://grafana:3000", "-e", "GRAFANA_AUTH=$gfauth") } else { @() }
App incident-bot incident_bot app-node-1 (@("-p", "8095:8095", "-e", "O2_AUTH=$o2auth") + $gfEnv)
App eval-job eval_job app-node-1 @("-e", "EVAL_EVERY=120")
App loadgen loadgen app-node-1 @("-e", "BASE_RPS=0.4")

Write-Host "`nOpenObserve http://localhost:5080$(if ($Grafana) { ' | Grafana http://localhost:3000' }) | Gateway http://localhost:8080/docs | Incidents http://localhost:8095/incidents"

