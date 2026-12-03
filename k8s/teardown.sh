#!/bin/sh
# Remove a bot from the cluster: sh k8s/teardown.sh [kai-bot]. Slack app + .env stay untouched.
# Tearing down scai-bot also removes the shared SearXNG.
set -eu
BOT=${1:-scai-bot}
K="kubectl --context ${KUBE_CONTEXT:?set KUBE_CONTEXT} -n ${KUBE_NAMESPACE:?set KUBE_NAMESPACE}"
$K delete deploy,service,configmap,secret,pvc -l app=$BOT --ignore-not-found
echo "cluster clean. To also remove the Slack app: slack app delete --environment deployed"
