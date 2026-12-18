#!/bin/sh
# Installs kind, kubectl and helm into ~/.local/bin inside the Podman machine (from official release URLs).
set -eu
BIN="$HOME/.local/bin"; mkdir -p "$BIN"
if [ ! -x "$BIN/kind" ]; then
  curl -fsSLo "$BIN/kind" https://github.com/kubernetes-sigs/kind/releases/latest/download/kind-linux-amd64
  chmod +x "$BIN/kind"
fi
if [ ! -x "$BIN/kubectl" ]; then
  v=$(curl -fsSL https://dl.k8s.io/release/stable.txt)
  curl -fsSLo "$BIN/kubectl" "https://dl.k8s.io/release/$v/bin/linux/amd64/kubectl"
  chmod +x "$BIN/kubectl"
fi
if [ ! -x "$BIN/helm" ]; then
  v=$(curl -fsSL https://api.github.com/repos/helm/helm/releases/latest | sed -n 's/.*"tag_name": *"\([^"]*\)".*/\1/p' | head -1)
  curl -fsSL "https://get.helm.sh/helm-$v-linux-amd64.tar.gz" | tar -xz -C /tmp
  mv /tmp/linux-amd64/helm "$BIN/helm"
fi
"$BIN/kind" version; "$BIN/kubectl" version --client | head -1; "$BIN/helm" version --short
