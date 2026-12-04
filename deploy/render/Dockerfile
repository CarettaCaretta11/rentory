# One-container build of the whole demo for Render's free plan (see render.yaml and docs/demo.md).
# Render's free plan gives one web service, so everything the demo needs runs in this container,
# started by supervisord: Caddy (web server), the backend, the background-jobs worker and Mailpit
# (the demo email inbox). The database is Render's free PostgreSQL. Build context: the repo root.

# 1. Production build of the frontend
FROM node:22-alpine AS frontend
WORKDIR /app
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# 2. The Caddy web server binary
FROM caddy:2 AS caddy

# 3. Backend + everything else
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app/backend

# Mailpit (demo inbox), official static Linux build
ADD https://github.com/axllent/mailpit/releases/latest/download/mailpit-linux-amd64.tar.gz /tmp/mailpit.tar.gz
RUN tar -xzf /tmp/mailpit.tar.gz -C /usr/local/bin mailpit && rm /tmp/mailpit.tar.gz

COPY --from=caddy /usr/bin/caddy /usr/local/bin/caddy
COPY backend/ ./
RUN pip install --no-cache-dir -e . supervisor
COPY --from=frontend /app/dist /srv
COPY deploy/render/Caddyfile /etc/caddy/Caddyfile
COPY deploy/render/supervisord.conf /etc/supervisord.conf
COPY deploy/render/start.sh /start.sh
RUN chmod +x /start.sh

CMD ["/start.sh"]
