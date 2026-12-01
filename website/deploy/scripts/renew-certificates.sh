#!/usr/bin/env bash
# Renews certificates that are close to expiry and reloads nginx. Run by auto-router-renew.timer.
set -euo pipefail

cd "$(dirname "$0")/.."

docker compose run --rm certbot renew --webroot --webroot-path /var/www/certbot --quiet
docker compose exec -T nginx nginx -s reload
