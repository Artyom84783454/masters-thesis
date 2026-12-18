#!/bin/sh
# Generate N namespaced copies of podinfo (app-01..app-N) inside an apps repo.
# Usage: set-scale.sh <repo-dir> <N>
set -eu
repo=${1:?repo dir}; n=${2:?number of apps}
rm -rf "$repo/envs" && mkdir -p "$repo/envs"
{
  echo "apiVersion: kustomize.config.k8s.io/v1beta1"
  echo "kind: Kustomization"
  echo "resources:"
} > "$repo/kustomization.yaml"
i=1
while [ "$i" -le "$n" ]; do
  ns=$(printf 'app-%02d' "$i")
  mkdir -p "$repo/envs/$ns"
  cat > "$repo/envs/$ns/kustomization.yaml" <<EOF
apiVersion: kustomize.config.k8s.io/v1beta1
kind: Kustomization
namespace: $ns
resources:
  - ../../base
EOF
  echo "  - envs/$ns" >> "$repo/kustomization.yaml"
  i=$((i + 1))
done
# optional marker ConfigMap (pull repo only): changing it forces a real sync, used to reset self-heal backoff
[ -f "$repo/marker.yaml" ] && echo "  - marker.yaml" >> "$repo/kustomization.yaml"
echo "scale set to $n apps in $repo"
