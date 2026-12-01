# Static site: build with Astro, serve with nginx.
# Build context is website/ (see deploy/docker-compose.yml).
FROM node:24-alpine AS build
WORKDIR /app

COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund

COPY astro.config.mjs tsconfig.json ./
COPY public ./public
COPY src ./src
RUN npm run build

FROM nginx:1.28-alpine

# openssl creates a temporary self-signed certificate until Let's Encrypt has issued one.
RUN apk add --no-cache openssl \
  && rm -f /etc/nginx/conf.d/default.conf

COPY deploy/nginx/nginx.conf /etc/nginx/nginx.conf
COPY deploy/nginx/snippets/ /etc/nginx/snippets/
COPY deploy/nginx/templates/ /etc/nginx/templates/
COPY deploy/nginx/40-select-certificate.sh /docker-entrypoint.d/40-select-certificate.sh
RUN sed -i 's/\r$//' /docker-entrypoint.d/40-select-certificate.sh \
  && chmod 0755 /docker-entrypoint.d/40-select-certificate.sh

COPY --from=build /app/dist /usr/share/nginx/html

HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
  CMD wget -q -O /dev/null http://127.0.0.1/nginx-health || exit 1
