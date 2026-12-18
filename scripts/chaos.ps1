# Incident scenarios for the Acme Insights lab (Podman version).
#   ./scripts/chaos.ps1 -Scenario noisy-neighbour          # start
#   ./scripts/chaos.ps1 -Scenario noisy-neighbour -Stop    # heal
#   ./scripts/chaos.ps1 -List
# Every start/stop is posted to the incident bot, so it lands on the incident
# timeline and becomes the ground truth for time-to-detect.
param(
  [ValidateSet("noisy-neighbour", "bad-deploy", "slow-sql", "network-latency", "gpu-xid", "llm-crash", "db-down")]
  [string]$Scenario,
  [switch]$Stop,
  [switch]$List
)
$scenarios = [ordered]@{
  "noisy-neighbour" = @("inference", "Re-index batch job lands on the inference node and fills the LLM's slots and KV cache")
  "bad-deploy"      = @("agent",     "agent-service v1.3.0 ships a prompt change that produces invalid SQL")
  "slow-sql"        = @("database",  "Revenue queries lose their index and do full scans")
  "network-latency" = @("network",   "400 ms added on the path between agents and the LLM (llm-gw)")
  "gpu-xid"         = @("compute",   "The (simulated) GPU reports XID 79: fell off the bus")
  "llm-crash"       = @("inference", "The LLM server process dies")
  "db-down"         = @("database",  "Postgres stops")
}
if ($List -or -not $Scenario) { $scenarios.GetEnumerator() | ForEach-Object { "{0,-16} {1,-10} {2}" -f $_.Key, $_.Value[0], $_.Value[1] }; return }

$root = Split-Path $PSScriptRoot -Parent
$action = if ($Stop) { "stop" } else { "start" }
$layer, $detail = $scenarios[$Scenario]

function Send-Event($kind, $name, $act, $text) {
  $body = @{ kind = $kind; name = $name; action = $act; detail = $text; layer = $layer } | ConvertTo-Json
  try { Invoke-RestMethod -Method Post http://localhost:8095/event -ContentType application/json -Body $body | Out-Null }
  catch { Write-Warning "incident bot unreachable: $($_.Exception.Message)" }
}
function Set-Flag($flag, $on) {
  podman exec agents python -c "import httpx; print(httpx.post('http://localhost:8090/chaos', params={'flag':'$flag','on':'$on'}).json())"
}

Send-Event "chaos" $Scenario $action $detail
switch ($Scenario) {
  "noisy-neighbour" {
    if ($Stop) { podman rm -f reindex-job | Out-Null }
    else {
      podman rm -f reindex-job 2>$null | Out-Null
      podman run -d --name reindex-job --network acme-net -e OTEL_SERVICE_NAME=reindex-job `
        -e OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-collector:4318 `
        -e "OTEL_RESOURCE_ATTRIBUTES=k8s.node.name=gpu-node-1,k8s.pod.name=reindex-job-0,k8s.namespace.name=batch" `
        -e CONCURRENCY=12 -e DURATION=900 localhost/acme-app:dev python -m acme.reindex_job | Out-Null
    }
  }
  "bad-deploy" {
    $version = if ($Stop) { "1.2.0 (rollback)" } else { "1.3.0" }
    Send-Event "deploy" "agent-service" $action "agent-service $version"
    Set-Flag "bad_prompt" (-not $Stop).ToString().ToLower()
  }
  "slow-sql" { Set-Flag "slow_sql" (-not $Stop).ToString().ToLower() }
  "network-latency" {
    $ms = if ($Stop) { 0 } else { 400 }
    podman exec llm-gw python -c "import httpx; print(httpx.put('http://localhost:9100/delay?ms=$ms').text)"
  }
  "gpu-xid" {
    if ($Stop) { podman exec fake-dcgm rm -f /tmp/inject_xid } else { podman exec fake-dcgm touch /tmp/inject_xid }
  }
  "llm-crash" { if ($Stop) { podman start llm-sim | Out-Null } else { podman stop llm-sim | Out-Null } }
  "db-down"   { if ($Stop) { podman start postgres | Out-Null } else { podman stop postgres | Out-Null } }
}
Write-Host "$Scenario $action ($layer): $detail"
