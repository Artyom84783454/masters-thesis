#!/bin/sh
# Switch the pull experiment between variants:
#   off -> pure pull (Argo CD polls Git every 120s + up to 60s jitter)
#   on  -> hybrid   (Gitea webhook tells Argo CD to refresh immediately)
# Usage: argocd-webhook.sh on|off|status
set -eu
PW=$(cat "$HOME/gitops-thesis/.secrets/gitea-admin-password")
API=http://127.0.0.1:3000/api/v1/repos/thesis/apps-pull/hooks
ID=$(curl -fs -u "thesis-admin:$PW" "$API" | python3 -c 'import sys,json;print([h["id"] for h in json.load(sys.stdin) if h["type"]=="gogs"][0])')
case ${1:-status} in
  on|off)
    active=$([ "$1" = on ] && echo true || echo false)
    curl -fs -u "thesis-admin:$PW" -X PATCH -H 'Content-Type: application/json' \
      -d "{\"active\":$active}" "$API/$ID" >/dev/null ;;
  status) ;;
  *) echo "usage: $0 on|off|status" >&2; exit 2 ;;
esac
curl -fs -u "thesis-admin:$PW" "$API/$ID" | python3 -c 'import sys,json;h=json.load(sys.stdin);print("argocd webhook:", "ON (hybrid)" if h["active"] else "OFF (pure pull, polling)")'
