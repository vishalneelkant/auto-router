#!/usr/bin/env bash
# Starts the Auto Router website stack on boot and refreshes DOMAIN/ALLOWED_ORIGINS
# from EC2 IMDSv2 when running directly on an ephemeral public IPv4 address.
set -euo pipefail

DEPLOY_DIR="$(cd "$(dirname "$0")/.." && pwd)"
ENV_FILE="$DEPLOY_DIR/.env"

if [[ ! -f $ENV_FILE ]]; then
  echo "error: missing $ENV_FILE" >&2
  exit 1
fi

CURRENT_DOMAIN="$(sed -n 's/^DOMAIN=//p' "$ENV_FILE" | tail -n 1)"

# Only refresh when DOMAIN is an IPv4 literal; custom hostnames stay untouched.
if [[ $CURRENT_DOMAIN =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
  TOKEN="$(curl -fsS --max-time 3 -X PUT "http://169.254.169.254/latest/api/token" \
    -H "X-aws-ec2-metadata-token-ttl-seconds: 60" || true)"
  if [[ -n $TOKEN ]]; then
    PUBLIC_IP="$(curl -fsS --max-time 3 -H "X-aws-ec2-metadata-token: $TOKEN" \
      "http://169.254.169.254/latest/meta-data/public-ipv4" || true)"
    if [[ $PUBLIC_IP =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ && $PUBLIC_IP != "$CURRENT_DOMAIN" ]]; then
      echo "==> Public IP changed ($CURRENT_DOMAIN -> $PUBLIC_IP); updating $ENV_FILE"
      TMP_ENV="$(mktemp "${ENV_FILE}.XXXXXX")"
      chmod 0600 "$TMP_ENV"
      sed -e "s|^DOMAIN=.*|DOMAIN=$PUBLIC_IP|" \
          -e "s|^ALLOWED_ORIGINS=.*|ALLOWED_ORIGINS=https://$PUBLIC_IP|" \
          "$ENV_FILE" > "$TMP_ENV"
      mv "$TMP_ENV" "$ENV_FILE"
    fi
  fi
fi

cd "$DEPLOY_DIR"
exec docker compose up -d --remove-orphans
