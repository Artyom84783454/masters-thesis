#!/bin/sh
# Idempotent Gitea setup: admin user, org "thesis", repos apps-push / apps-pull,
# local working clones in ~/gitops-thesis/work, webhooks.
set -eu
ROOT=$HOME/gitops-thesis
API=http://127.0.0.1:3000/api/v1
ADMIN=thesis-admin
PW=$(cat "$ROOT/.secrets/gitea-admin-password")
AUTH="$ADMIN:$PW"

api() { # method path [json]
  curl -fsS -u "$AUTH" -X "$1" -H 'Content-Type: application/json' "$API$2" ${3:+-d "$3"}
}
exists() { curl -fs -o /dev/null -u "$AUTH" "$API$1"; }

# 1. admin user (CLI inside the container, no web installer)
docker exec -u git gitea gitea admin user list | grep -q " $ADMIN " ||
  docker exec -u git gitea gitea admin user create --admin --username "$ADMIN" \
    --password "$PW" --email admin@thesis.local --must-change-password=false

# 2. organisation + public repos
exists /orgs/thesis || api POST /orgs '{"username":"thesis","visibility":"public"}' >/dev/null
for r in apps-push apps-pull; do
  exists "/repos/thesis/$r" ||
    api POST /orgs/thesis/repos "{\"name\":\"$r\",\"private\":false,\"default_branch\":\"main\"}" >/dev/null
done

# 3. local working clones, initial content = 1 app
umask 077
printf 'http://%s:%s@127.0.0.1:3000\n' "$ADMIN" "$(printf %s "$PW" | python3 -c 'import sys,urllib.parse;print(urllib.parse.quote(sys.stdin.read(),safe=""))')" \
  > "$ROOT/.secrets/git-credentials"
umask 022
mkdir -p "$ROOT/work"
for r in apps-push apps-pull; do
  d=$ROOT/work/$r
  [ -d "$d/.git" ] && continue
  mkdir -p "$d" && cp -r "$ROOT/apps-template/base" "$d/"
  [ "$r" = apps-push ] && cp "$ROOT/apps-template/Jenkinsfile" "$d/"
  "$ROOT/scripts/set-scale.sh" "$d" 1 >/dev/null
  git -C "$d" init -q -b main
  git -C "$d" config user.name "thesis-bot"
  git -C "$d" config user.email "bot@thesis.local"
  git -C "$d" config credential.helper "store --file $ROOT/.secrets/git-credentials"
  git -C "$d" remote add origin "http://127.0.0.1:3000/thesis/$r.git"
  git -C "$d" add -A && git -C "$d" commit -qm "init: podinfo x1"
  git -C "$d" push -q -u origin main
done

# 4. webhooks
hook() { # repo type url active
  api GET "/repos/thesis/$1/hooks" | grep -q "\"$3\"" && return 0
  api POST "/repos/thesis/$1/hooks" \
    "{\"type\":\"$2\",\"active\":$4,\"events\":[\"push\"],\"config\":{\"url\":\"$3\",\"content_type\":\"json\"}}" >/dev/null
}
# push model: always on
hook apps-push gitea "http://jenkins:8080/generic-webhook-trigger/invoke?token=apps-push" true
# hybrid model: OFF by default (pure pull = polling); toggle with scripts/argocd-webhook.sh on|off
hook apps-pull gogs "http://192.168.201.2:30080/api/webhook" false

echo "gitea ready: http://localhost:3000  (user $ADMIN, password in .secrets/gitea-admin-password)"
