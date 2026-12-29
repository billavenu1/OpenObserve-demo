#!/bin/sh
# Incident scenarios for the Kubernetes lab.  Usage: k8s/chaos.sh <scenario> [start|stop]
set -eu
export PATH="$HOME/.local/bin:$PATH"
S=${1:-list}; A=${2:-start}
event() {  # post to the incident bot through its NodePort so it lands on the timeline
  curl -fsS -X POST http://localhost:8096/event -H 'Content-Type: application/json' \
    -d "{\"kind\":\"$1\",\"name\":\"$2\",\"action\":\"$A\",\"layer\":\"$3\",\"detail\":\"$4\"}" >/dev/null || true
}
flag() {  # agent-service chaos flags
  kubectl -n acme-apps exec deploy/agents -- python -c \
    "import httpx; print(httpx.post('http://localhost:8090/chaos', params={'flag':'$1','on':'$2'}).json())"
}
on() { [ "$A" = start ] && echo true || echo false; }
case "$S" in
  noisy-neighbour)
    event chaos "$S" inference "reindex CronJob floods the model server with long requests"
    if [ "$A" = start ]; then
      kubectl -n batch delete job reindex-manual --ignore-not-found
      # The slowdown comes from the job's requests to llm-sim, not from where its pod runs. It is pinned to
      # the inference node only so that it also shows up in that node's row on the drill-down board.
      kubectl -n batch create job reindex-manual --from=cronjob/reindex --dry-run=client -o json \
        | python3 -c "import json,sys; j=json.load(sys.stdin); j['spec']['template']['spec']['nodeSelector']={'gpu.sim':'true'}; print(json.dumps(j))" \
        | kubectl apply -f -
    else
      kubectl -n batch delete job reindex-manual --ignore-not-found
      # A taint would not help: the job reaches llm-sim over the network from any node.
      echo "fix: give batch traffic its own model server replica, or cap the job's CONCURRENCY and max_tokens"
    fi ;;
  bad-deploy)
    event deploy agent-service agent "agent-service $( [ "$A" = start ] && echo 1.3.0 || echo '1.2.0 (rollback)')"
    event chaos "$S" agent "prompt change produces invalid SQL"
    flag bad_prompt "$(on)" ;;
  slow-sql)        event chaos "$S" database "revenue queries do full scans"; flag slow_sql "$(on)" ;;
  network-latency)
    event chaos "$S" network "400 ms on the agents -> LLM path"
    ms=$( [ "$A" = start ] && echo 400 || echo 0 )
    kubectl -n acme-inference exec deploy/llm-gw -- python -c \
      "import httpx; print(httpx.put('http://localhost:9100/delay?ms=$ms').text)" ;;
  gpu-xid)
    event chaos "$S" compute "simulated XID 79"
    if [ "$A" = start ]; then kubectl -n acme-inference exec ds/nvidia-dcgm-exporter -- touch /tmp/inject_xid
    else kubectl -n acme-inference exec ds/nvidia-dcgm-exporter -- rm -f /tmp/inject_xid; fi ;;
  llm-crash)
    event chaos "$S" inference "LLM server scaled to zero"
    kubectl -n acme-inference scale deploy/llm-sim --replicas="$( [ "$A" = start ] && echo 0 || echo 1 )" ;;
  db-down)
    event chaos "$S" database "Postgres scaled to zero"
    kubectl -n acme-data scale statefulset/postgres --replicas="$( [ "$A" = start ] && echo 0 || echo 1 )" ;;
  oom-kill)
    event chaos "$S" kubernetes "agents memory limit cut to 64Mi -> OOMKilled, crash loop"
    # The request must not exceed the limit, so lower both (Kubernetes rejects the change otherwise).
    if [ "$A" = start ]; then kubectl -n acme-apps set resources deploy/agents --requests=memory=48Mi --limits=memory=64Mi
    else kubectl -n acme-apps set resources deploy/agents --requests=memory=192Mi --limits=memory=512Mi; fi ;;
  *) echo "scenarios: noisy-neighbour bad-deploy slow-sql network-latency gpu-xid llm-crash db-down oom-kill"; exit 0 ;;
esac
echo "$S $A"
