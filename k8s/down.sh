#!/bin/sh
# Deletes the kind cluster (all lab data in it goes with it).
export PATH="$HOME/.local/bin:$PATH" KIND_EXPERIMENTAL_PROVIDER=podman
kind delete cluster --name acme
