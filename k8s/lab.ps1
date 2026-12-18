# Windows entry point for the Kubernetes lab. Runs the k8s/*.sh scripts inside the Podman machine.
#   ./k8s/lab.ps1 up                      # create cluster, load images, deploy everything, upload dashboards + alerts
#   ./k8s/lab.ps1 up grafana              # the same, plus the optional Grafana
#   ./k8s/lab.ps1 chaos noisy-neighbour   # start a scenario   (add "stop" to heal)
#   ./k8s/lab.ps1 kubectl get pods -A     # any kubectl command
#   ./k8s/lab.ps1 start                   # after a reboot: start the stopped cluster nodes
#   ./k8s/lab.ps1 down
# A plain (non-advanced) script, so flags like -A and -o pass through to kubectl in $args.
param([string]$Command = "up")
$Rest = $args
$machine = "podman-machine-default"
$root = (Resolve-Path (Split-Path $PSScriptRoot -Parent)).Path
$linux = "/mnt/" + $root.Substring(0, 1).ToLower() + ($root.Substring(2) -replace "\\", "/")
function Invoke-Machine($cmd) { podman machine ssh $machine $cmd }

switch ($Command) {
  "up" {
    $grafana = if ($Rest -contains "grafana") { "WITH_GRAFANA=1 " } else { "" }
    Invoke-Machine "${grafana}sh '$linux/k8s/up.sh'"
    $env:O2_URL = "http://localhost:5081"; $env:ACME_WEBHOOK = "http://incident-bot.acme-apps:8095/alert"
    Write-Host "waiting for OpenObserve on :5081..."
    for ($i = 0; $i -lt 30; $i++) { try { Invoke-WebRequest http://localhost:5081/healthz -UseBasicParsing | Out-Null; break } catch { Start-Sleep 5 } }
    python "$root/dashboards/build_dashboards.py" --upload
    python "$root/alerts/build_alerts.py" --upload --k8s
    Remove-Item Env:O2_URL, Env:ACME_WEBHOOK
  }
  "start"   { Invoke-Machine "systemd-run --scope --user -p Delegate=yes podman start acme-control-plane acme-worker acme-worker2 >/dev/null; PATH=`$HOME/.local/bin:`$PATH kubectl wait --for=condition=Ready nodes --all --timeout=180s" }
  "down"    { Invoke-Machine "sh '$linux/k8s/down.sh'" }
  "chaos"   { Invoke-Machine "sh '$linux/k8s/chaos.sh' $($Rest -join ' ')" }
  "kubectl" { Invoke-Machine "PATH=`$HOME/.local/bin:`$PATH kubectl $($Rest -join ' ')" }
  default   { Write-Host "usage: lab.ps1 up [grafana] | start | down | chaos <scenario> [stop] | kubectl <args>" }
}
