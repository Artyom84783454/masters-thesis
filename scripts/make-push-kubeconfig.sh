#!/bin/sh
# Build a kubeconfig for Jenkins from the jenkins-deployer ServiceAccount token.
# Server address is the minikube node IP on the docker network that Jenkins joins.
set -eu
CTX=gitops-push
SERVER=https://192.168.200.2:8443
OUT=${1:-$HOME/gitops-thesis/.secrets/kubeconfig-push}

kubectl --context "$CTX" apply -f "$HOME/gitops-thesis/infra/push-rbac.yaml" >/dev/null
i=0
until TOKEN=$(kubectl --context "$CTX" -n ci-system get secret jenkins-deployer-token -o jsonpath='{.data.token}' | base64 -d) && [ -n "$TOKEN" ]; do
  i=$((i + 1)); [ "$i" -gt 20 ] && { echo "token not issued" >&2; exit 1; }; sleep 1
done
CA=$(kubectl --context "$CTX" config view --raw --minify -o jsonpath='{.clusters[0].cluster.certificate-authority}')

umask 077
cat > "$OUT" <<EOF
apiVersion: v1
kind: Config
clusters:
  - name: gitops-push
    cluster:
      server: $SERVER
      certificate-authority-data: $(base64 -w0 "$CA")
users:
  - name: jenkins-deployer
    user:
      token: $TOKEN
contexts:
  - name: jenkins@gitops-push
    context: { cluster: gitops-push, user: jenkins-deployer }
current-context: jenkins@gitops-push
EOF
echo "kubeconfig written to $OUT"
