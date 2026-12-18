#!/bin/sh
# Kubernetes version of the Acme Insights lab: kind on rootless Podman.
# Runs inside the Podman machine (k8s/up.ps1 calls it from Windows).
set -eu
export PATH="$HOME/.local/bin:$PATH" KIND_EXPERIMENTAL_PROVIDER=podman
REPO=$(cd "$(dirname "$0")/.." && pwd)
cd "$REPO"
envval() { sed -n "s/^$1=//p" .env | tr -d '\r' | head -1; }
O2_USER=$(envval O2_USER); O2_PASSWORD=$(envval O2_PASSWORD)
GF_USER=$(envval GRAFANA_USER); GF_PASSWORD=$(envval GRAFANA_PASSWORD)
b64() { printf '%s' "$1" | base64 -w0; }

sh k8s/install-tools.sh >/dev/null

# 1. cluster
if ! kind get clusters 2>/dev/null | grep -qx acme; then
  systemd-run --scope --user -p "Delegate=yes" kind create cluster --config k8s/kind.yaml
fi
kubectl config use-context kind-acme >/dev/null

# 2. images: everything the lab uses comes from the local rootless store.
# `kind load` streams through `podman exec -i`, which stalls on big images under rootless
# Podman, so copy the archive into each worker and import it with ctr from the file.
load_image() {
  tar="$HOME/.cache/acme-img.tar"; mkdir -p "$HOME/.cache"; rm -f "$tar"
  podman image exists "$1" || podman pull "$1" || { echo "could not pull $1" >&2; exit 1; }
  podman save "$1" -o "$tar" || { echo "could not save $1" >&2; exit 1; }
  for node in acme-worker acme-worker2; do
    podman cp "$tar" "$node:/var/acme-img.tar"
    podman exec "$node" ctr -n k8s.io images import --all-platforms /var/acme-img.tar >/dev/null \
      || { echo "could not import $1 on $node" >&2; exit 1; }
    podman exec "$node" rm -f /var/acme-img.tar
  done
  rm -f "$tar"
}
# Grafana is optional: WITH_GRAFANA=1 (or `./k8s/lab.ps1 up grafana`) adds it.
GRAFANA_IMG=""
if [ "${WITH_GRAFANA:-}" = 1 ]; then GRAFANA_IMG="localhost/acme-grafana:dev"; fi
for img in ${IMAGES:-localhost/acme-app:dev $GRAFANA_IMG public.ecr.aws/zinclabs/openobserve:v1.0.4 \
           ghcr.io/llm-d/llm-d-inference-sim:v0.11.2 docker.io/pgvector/pgvector:1.0.0-pg17-bookworm \
           docker.io/otel/opentelemetry-collector-contrib:0.156.0}; do
  echo "loading $img"; load_image "$img"
done
[ "${IMAGES_ONLY:-}" = 1 ] && exit 0

# 3. namespaces, secrets, config
for ns in observability acme-apps acme-data acme-inference batch loadgen; do
  kubectl get ns $ns >/dev/null 2>&1 || kubectl create ns $ns
done
kubectl -n observability create secret generic o2-root --from-literal=user="$O2_USER" \
  --from-literal=password="$O2_PASSWORD" --dry-run=client -o yaml | kubectl apply -f -
kubectl -n observability create secret generic o2-auth --from-literal=basic="$(b64 "$O2_USER:$O2_PASSWORD")" \
  --dry-run=client -o yaml | kubectl apply -f -
kubectl -n observability create secret generic grafana-admin --from-literal=user="$GF_USER" \
  --from-literal=password="$GF_PASSWORD" --dry-run=client -o yaml | kubectl apply -f -
kubectl -n acme-apps create secret generic lab-auth --from-literal=o2="$(b64 "$O2_USER:$O2_PASSWORD")" \
  --from-literal=grafana="$(b64 "$GF_USER:$GF_PASSWORD")" --dry-run=client -o yaml | kubectl apply -f -
kubectl -n acme-data create configmap postgres-seed --from-file=seed.sql=db/seed.sql \
  --dry-run=client -o yaml | kubectl apply -f -
if [ "${WITH_GRAFANA:-}" = 1 ]; then
kubectl -n observability create configmap grafana-datasources --from-file=grafana/provisioning/datasources \
  --dry-run=client -o yaml | kubectl apply -f -
kubectl -n observability create configmap grafana-providers --from-file=grafana/provisioning/dashboards \
  --dry-run=client -o yaml | kubectl apply -f -
kubectl -n observability create configmap grafana-dashboards --from-file=grafana/dashboards \
  --dry-run=client -o yaml | kubectl apply -f -
fi

# 4. workloads
for f in k8s/manifests/*.yaml; do
  case "$f" in *grafana*) [ "${WITH_GRAFANA:-}" = 1 ] || continue ;; esac
  kubectl apply -f "$f"
done
# Without Grafana, the incident bot writes markers to OpenObserve only.
if [ "${WITH_GRAFANA:-}" != 1 ]; then kubectl -n acme-apps set env deploy/incident-bot GRAFANA_URL- >/dev/null; fi
helm repo add open-telemetry https://open-telemetry.github.io/opentelemetry-helm-charts >/dev/null 2>&1 || true
helm repo update open-telemetry >/dev/null
CHART_VERSION=0.185.0   # opentelemetry-collector chart the lab was tested with
helm upgrade --install otel-agent open-telemetry/opentelemetry-collector --version "$CHART_VERSION" -n observability -f k8s/helm/otel-agent.yaml
helm upgrade --install otel-cluster open-telemetry/opentelemetry-collector --version "$CHART_VERSION" -n observability -f k8s/helm/otel-cluster.yaml

echo "waiting for workloads..."
kubectl -n observability rollout status statefulset/openobserve --timeout=300s
for ns in acme-data acme-inference acme-apps loadgen observability; do
  kubectl -n $ns wait --for=condition=Ready pods --all --timeout=300s || true
done
kubectl get pods -A -o wide | grep -v kube-system
echo "OpenObserve http://localhost:5081 | Gateway http://localhost:8081/docs | Incidents http://localhost:8096/incidents"
