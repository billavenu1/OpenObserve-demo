#!/bin/sh
# Installs kind, kubectl and helm into ~/.local/bin inside the Podman machine (from official release URLs).
set -eu
BIN="$HOME/.local/bin"; mkdir -p "$BIN"
# Versions the lab was tested with. Delete ~/.local/bin/{kind,kubectl,helm} to reinstall after changing them.
KIND_VERSION=v0.33.0 KUBECTL_VERSION=v1.38.0 HELM_VERSION=v4.3.3
if [ ! -x "$BIN/kind" ]; then
  curl -fsSLo "$BIN/kind" "https://github.com/kubernetes-sigs/kind/releases/download/$KIND_VERSION/kind-linux-amd64"
  chmod +x "$BIN/kind"
fi
if [ ! -x "$BIN/kubectl" ]; then
  curl -fsSLo "$BIN/kubectl" "https://dl.k8s.io/release/$KUBECTL_VERSION/bin/linux/amd64/kubectl"
  chmod +x "$BIN/kubectl"
fi
if [ ! -x "$BIN/helm" ]; then
  curl -fsSL "https://get.helm.sh/helm-$HELM_VERSION-linux-amd64.tar.gz" | tar -xz -C /tmp
  mv /tmp/linux-amd64/helm "$BIN/helm"
fi
"$BIN/kind" version; "$BIN/kubectl" version --client | head -1; "$BIN/helm" version --short
