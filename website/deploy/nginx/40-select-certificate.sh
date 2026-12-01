#!/bin/sh
# Points /etc/nginx/certs/current at the Let's Encrypt certificate for $DOMAIN, or at a
# short-lived self-signed one so nginx can start (and answer ACME challenges) before issuance.
set -eu

: "${DOMAIN:?DOMAIN must be set}"

live="/etc/letsencrypt/live/${DOMAIN}"
certs="/etc/nginx/certs"
mkdir -p "$certs"

if [ -s "$live/fullchain.pem" ] && [ -s "$live/privkey.pem" ]; then
  ln -sfn "$live" "$certs/current"
  echo "40-select-certificate: using the Let's Encrypt certificate for ${DOMAIN}"
  exit 0
fi

fallback="$certs/self-signed"
if [ ! -s "$fallback/privkey.pem" ]; then
  mkdir -p "$fallback"
  openssl req -x509 -nodes -newkey rsa:2048 -days 7 -subj "/CN=${DOMAIN}" \
    -keyout "$fallback/privkey.pem" -out "$fallback/fullchain.pem" 2>/dev/null
  chmod 0600 "$fallback/privkey.pem"
fi
ln -sfn "$fallback" "$certs/current"
echo "40-select-certificate: no certificate for ${DOMAIN} yet, using a temporary self-signed one"
