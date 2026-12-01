#!/usr/bin/env bash
# Pulls the latest commit of the deployed ref and rebuilds both containers with no downtime
# beyond the container restart.
set -euo pipefail

cd "$(dirname "$0")/.."

if [[ -z "${DEPLOY_REF:-}" && -f .env ]]; then
  DEPLOY_REF="$(sed -n 's/^DEPLOY_REF=//p' .env | tail -n 1)"
fi
DEPLOY_REF="${DEPLOY_REF:-main}"

git -C .. fetch --quiet origin "$DEPLOY_REF"
git -C .. reset --hard --quiet "origin/$DEPLOY_REF"
docker compose up -d --build --remove-orphans
docker image prune --force --filter "until=168h" >/dev/null
docker compose ps
