#!/bin/sh
# Start / stop / check the whole stand.
# Usage: stand.sh up|down|status
set -eu
export PATH="$HOME/.local/bin:$PATH"
ROOT=$HOME/gitops-thesis
case ${1:-status} in
  up)
    minikube start -p gitops-push >/dev/null
    minikube start -p gitops-pull >/dev/null
    docker compose -f "$ROOT/infra/compose.yaml" up -d ;;
  down)
    docker compose -f "$ROOT/infra/compose.yaml" stop
    minikube stop -p gitops-pull >/dev/null
    minikube stop -p gitops-push >/dev/null ;;
  status) ;;
  *) echo "usage: $0 up|down|status" >&2; exit 2 ;;
esac
echo "== clusters";  minikube profile list -o json | python3 -c 'import sys,json;[print(" ",p["Name"],p["Status"]) for p in json.load(sys.stdin).get("valid",[])]'
echo "== tools";     docker compose -f "$ROOT/infra/compose.yaml" ps --format '  {{.Name}} {{.Status}}'
if kubectl --context gitops-pull get ns argocd >/dev/null 2>&1; then
  echo "== argocd";  kubectl --context gitops-pull -n argocd get application apps-pull -o jsonpath='  apps-pull: {.status.sync.status} / {.status.health.status}{"\n"}'
  "$ROOT/scripts/argocd-webhook.sh" status | sed 's/^/  /'
fi
