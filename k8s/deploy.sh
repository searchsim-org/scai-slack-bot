#!/bin/sh
# Deploy (or redeploy) a bot to Kubernetes from the local checkout.
# Needs KUBE_CONTEXT and KUBE_NAMESPACE in the environment.
#   sh k8s/deploy.sh            -> scai-bot, tokens from .env
#   sh k8s/deploy.sh kai-bot    -> kai-bot,  tokens from .env.kai-bot
# Both bots share one SearXNG, which stays labelled app=scai-bot.
set -eu
cd "$(dirname "$0")/.."
BOT=${1:-scai-bot}
ENV=.env; [ "$BOT" = scai-bot ] || ENV=.env.$BOT
K="kubectl --context ${KUBE_CONTEXT:?set KUBE_CONTEXT} -n ${KUBE_NAMESPACE:?set KUBE_NAMESPACE}"

for v in LLM_API_KEY LLM_MODEL SLACK_BOT_TOKEN SLACK_APP_TOKEN; do
  grep -q "^$v=." $ENV || { echo "missing $v in $ENV (run 'slack install' and copy the tokens from the app settings page)"; exit 1; }
done
# kubectl keeps quotes literally, so KEY="value" would ship the quotes to the pod
grep -qE '^[A-Z_]+=["'"'"']' $ENV && { echo "remove the quotes around values in $ENV"; exit 1; }

COPYFILE_DISABLE=1 tar czf /tmp/$BOT-src.tgz --exclude=__pycache__ app.py pyproject.toml agent listeners thread_context
$K create configmap $BOT-src --from-file=src.tgz=/tmp/$BOT-src.tgz --dry-run=client -o yaml | $K label --local -f - app=$BOT -o yaml | $K apply -f -
$K delete secret $BOT-env --ignore-not-found >/dev/null
$K create secret generic $BOT-env --from-env-file=$ENV
$K label secret $BOT-env app=$BOT
rm -f /tmp/$BOT-src.tgz

# SearXNG (web_search backend). Secret key is generated once and kept across redeploys.
$K create configmap searxng-settings --from-file=settings.yml=k8s/searxng-settings.yml --from-file=limiter.toml=k8s/searxng-limiter.toml --dry-run=client -o yaml | $K label --local -f - app=scai-bot -o yaml | $K apply -f -
$K get secret searxng-secret >/dev/null 2>&1 || {
  $K create secret generic searxng-secret --from-literal=SEARXNG_SECRET="$(openssl rand -hex 32)"
  $K label secret searxng-secret app=scai-bot
}
$K apply -f k8s/searxng.yaml

sed "s/scai-bot/$BOT/g" k8s/deployment.yaml | $K apply -f -
$K rollout restart deploy/$BOT
$K rollout status deploy/$BOT --timeout=180s
$K logs -l app=$BOT,component!=searxng --tail=20
