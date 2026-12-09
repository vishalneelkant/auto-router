#!/usr/bin/env bash
# First-time HTTPS setup. Run on the server once DNS for DOMAIN and www.DOMAIN points at it:
#   ./scripts/init-letsencrypt.sh            # production certificate
#   STAGING=1 ./scripts/init-letsencrypt.sh  # Let's Encrypt staging, for dry runs
set -euo pipefail

cd "$(dirname "$0")/.."

if [[ ! -f .env ]]; then
  echo "deploy/.env is missing; copy .env.example and fill it in." >&2
  exit 1
fi
set -a
# shellcheck disable=SC1091
. ./.env
set +a
: "${DOMAIN:?Set DOMAIN in deploy/.env}"
: "${LETSENCRYPT_EMAIL:?Set LETSENCRYPT_EMAIL in deploy/.env}"

staging_args=()
if [[ "${STAGING:-0}" == "1" ]]; then
  staging_args=(--staging)
fi

# nginx starts with a temporary self-signed certificate and serves the ACME webroot.
docker compose up -d --build

domain_args=(--domain "$DOMAIN")
if getent ahosts "www.$DOMAIN" >/dev/null 2>&1; then
  domain_args+=(--domain "www.$DOMAIN")
fi

docker compose run --rm certbot certonly \
  --webroot --webroot-path /var/www/certbot \
  "${domain_args[@]}" \
  --email "$LETSENCRYPT_EMAIL" --agree-tos --no-eff-email \
  --non-interactive --keep-until-expiring \
  "${staging_args[@]}"

# Restart so the entrypoint switches nginx to the issued certificate.
docker compose restart nginx
echo "HTTPS is live for https://$DOMAIN"
