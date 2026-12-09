#!/usr/bin/env bash
# Runs on the instance as root, started over SSM by deploy-to-instance.sh. Installs Docker if it
# is missing, swaps in the uploaded website/ release, writes deploy/.env and (re)starts the stack.
#
# Usage: install-on-host.sh <unpacked website/ directory>
# Settings come from the environment: DOMAIN, AWS_REGION, CONTACT_FROM, CONTACT_TO,
# LETSENCRYPT_EMAIL and optionally SES_CONFIGURATION_SET.
set -euo pipefail
exec > >(tee -a /var/log/auto-router-deploy.log) 2>&1

# Keep in step with docker_compose_version and docker_buildx_version in terraform/variables.tf.
COMPOSE_VERSION=v5.1.3
BUILDX_VERSION=v0.34.0
APP_DIR=/opt/auto-router
LIVE=$APP_DIR/website
PLUGIN_DIR=/usr/local/lib/docker/cli-plugins

RELEASE="${1:?Usage: install-on-host.sh <unpacked website/ directory>}"
: "${DOMAIN:?}" "${AWS_REGION:?}" "${CONTACT_FROM:?}" "${CONTACT_TO:?}" "${LETSENCRYPT_EMAIL:?}"

echo "==> $(date -u +%FT%TZ) deploying to $DOMAIN"

case "$(uname -m)" in
  x86_64) COMPOSE_ARCH=x86_64 BUILDX_ARCH=amd64 ;;
  aarch64) COMPOSE_ARCH=aarch64 BUILDX_ARCH=arm64 ;;
  *) echo "Unsupported architecture $(uname -m)" >&2; exit 1 ;;
esac

if ! command -v docker >/dev/null 2>&1; then
  echo "==> Installing Docker"
  if command -v dnf >/dev/null 2>&1; then
    dnf install -y docker logrotate
  elif command -v apt-get >/dev/null 2>&1; then
    apt-get update -q
    DEBIAN_FRONTEND=noninteractive apt-get install -y -q docker.io logrotate
  else
    echo "No dnf or apt-get: install Docker manually, then rerun." >&2
    exit 1
  fi
fi
systemctl enable --now docker

install_plugin() {
  local name=$1 url=$2 checksum_url=$3 asset=$4
  local work
  work=$(mktemp -d)
  curl -fsSL -o "$work/$asset" "$url"
  curl -fsSL -o "$work/checksums" "$checksum_url"
  (cd "$work" && grep -E "[ *]$asset\$" checksums | sed 's/ \*/  /' | sha256sum -c -)
  install -D -m 0755 "$work/$asset" "$PLUGIN_DIR/$name"
  rm -rf "$work"
}

# Pinned plugins go in /usr/local, which Docker searches before the distribution's own (often older) ones.
if ! "$PLUGIN_DIR/docker-compose" version 2>/dev/null | grep -qF "${COMPOSE_VERSION#v}"; then
  echo "==> Installing Docker Compose $COMPOSE_VERSION"
  asset=docker-compose-linux-$COMPOSE_ARCH
  install_plugin docker-compose \
    "https://github.com/docker/compose/releases/download/$COMPOSE_VERSION/$asset" \
    "https://github.com/docker/compose/releases/download/$COMPOSE_VERSION/$asset.sha256" "$asset"
fi
if ! "$PLUGIN_DIR/docker-buildx" version 2>/dev/null | grep -qF "$BUILDX_VERSION"; then
  echo "==> Installing Docker Buildx $BUILDX_VERSION"
  asset=buildx-$BUILDX_VERSION.linux-$BUILDX_ARCH
  install_plugin docker-buildx \
    "https://github.com/docker/buildx/releases/download/$BUILDX_VERSION/$asset" \
    "https://github.com/docker/buildx/releases/download/$BUILDX_VERSION/checksums.txt" "$asset"
fi
docker compose version
docker buildx version

echo "==> Swapping in the new release (the previous one is kept in $APP_DIR/website.previous)"
mkdir -p "$APP_DIR"
if [[ -d $LIVE ]]; then
  if [[ -d $LIVE/deploy/logs ]]; then
    mv "$LIVE/deploy/logs" "$RELEASE/deploy/logs"
  fi
  rm -rf "$APP_DIR/website.previous"
  mv "$LIVE" "$APP_DIR/website.previous"
fi
mv "$RELEASE" "$LIVE"
mkdir -p "$LIVE/deploy/logs"

ORIGINS="https://$DOMAIN"
if [[ ! $DOMAIN =~ ^[0-9.]+$ ]]; then
  ORIGINS="$ORIGINS,https://www.$DOMAIN"
fi
umask 077
cat > "$LIVE/deploy/.env" <<ENV
DOMAIN=$DOMAIN
LETSENCRYPT_EMAIL=$LETSENCRYPT_EMAIL
AWS_REGION=$AWS_REGION
CONTACT_FROM=$CONTACT_FROM
CONTACT_TO=$CONTACT_TO
SES_CONFIGURATION_SET=${SES_CONFIGURATION_SET:-}
ALLOWED_ORIGINS=$ORIGINS
RATE_LIMIT_MAX=5
RATE_LIMIT_WINDOW_SECONDS=600
ENV
umask 022

echo "==> Installing log rotation, boot service, and the certificate renewal timer"
install -m 0644 "$LIVE/deploy/logrotate/auto-router-site" /etc/logrotate.d/auto-router-site
install -m 0644 \
  "$LIVE/deploy/systemd/auto-router-site.service" \
  "$LIVE/deploy/systemd/auto-router-renew.service" \
  "$LIVE/deploy/systemd/auto-router-renew.timer" \
  /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now auto-router-renew.timer
systemctl enable auto-router-site.service

echo "==> Building and starting the stack"
cd "$LIVE/deploy"
docker compose up -d --build --remove-orphans --wait --wait-timeout 300
docker image prune --force --filter "until=168h" >/dev/null
docker compose ps

echo "==> Local smoke test"
curl -fsSk -o /dev/null -w "home %{http_code}\n" -H "Host: $DOMAIN" https://127.0.0.1/
curl -fsSk -H "Host: $DOMAIN" https://127.0.0.1/api/health
echo
echo "==> Deploy complete"