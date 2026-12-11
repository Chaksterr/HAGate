#!/usr/bin/env bash
set -euo pipefail

export KUBECONFIG=/etc/rancher/k3s/k3s.yaml

pids=()
cleanup() {
  if ((${#pids[@]})); then
    kill "${pids[@]}" 2>/dev/null || true
    wait 2>/dev/null || true
  fi
}
trap cleanup EXIT

/usr/local/bin/k3s kubectl -n app port-forward svc/hagate-web 8080:80 --address 0.0.0.0 &
pids+=("$!")
/usr/local/bin/k3s kubectl -n monitoring port-forward svc/grafana 3000:3000 --address 0.0.0.0 &
pids+=("$!")
/usr/local/bin/k3s kubectl -n monitoring port-forward svc/prometheus 9090:9090 --address 0.0.0.0 &
pids+=("$!")

wait -n "${pids[@]}"
