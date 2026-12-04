#!/bin/sh
# Entry point of the Render container: prepare the database, then start everything.
set -e

# Render's connection string starts with postgres:// or postgresql://; SQLAlchemy needs the driver name.
case "$DATABASE_URL" in
  postgres://*)   DATABASE_URL="postgresql+psycopg://${DATABASE_URL#postgres://}" ;;
  postgresql://*) DATABASE_URL="postgresql+psycopg://${DATABASE_URL#postgresql://}" ;;
esac
export DATABASE_URL

# Links inside emails point to the public address Render gives the service.
export FRONTEND_URL="${FRONTEND_URL:-$RENDER_EXTERNAL_URL}"

cd /app/backend
alembic upgrade head
python -m app.seed   # adds the demo data only if it isn't there yet

exec supervisord -c /etc/supervisord.conf
