#!/bin/sh
set -eu

: "${SYNC_INTERVAL_MINUTES:?SYNC_INTERVAL_MINUTES is required}"

case "${SYNC_INTERVAL_MINUTES}" in
  ''|*[!0-9]*)
    echo "SYNC_INTERVAL_MINUTES must be a positive integer" >&2
    exit 1
    ;;
esac

if [ "${SYNC_INTERVAL_MINUTES}" -le 0 ] || [ "${SYNC_INTERVAL_MINUTES}" -gt 59 ]; then
  echo "SYNC_INTERVAL_MINUTES must be between 1 and 59" >&2
  exit 1
fi

LOG_DIR="/var/log/etl"
LOG_FILE="${LOG_DIR}/replicator.log"
ENV_FILE="/tmp/etl_cron_env"
CRON_FILE="/etc/cron.d/etl-replicator"

mkdir -p "${LOG_DIR}"
touch "${LOG_FILE}"

printenv | while IFS='=' read -r key value; do
  escaped_value=$(printf "%s" "$value" | sed "s/'/'\"'\"'/g")
  printf "export %s='%s'\n" "$key" "$escaped_value"
done > "${ENV_FILE}"

chmod 600 "${ENV_FILE}"

cat > "${CRON_FILE}" <<CRON
SHELL=/bin/sh
PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
TZ=${TZ:-UTC}

*/${SYNC_INTERVAL_MINUTES} * * * * root . ${ENV_FILE}; python /app/replicator.py >> ${LOG_FILE} 2>&1
CRON

chmod 0644 "${CRON_FILE}"

echo "[$(date -Iseconds)] replicator cron started, interval=${SYNC_INTERVAL_MINUTES} minute(s)" >> "${LOG_FILE}"

. "${ENV_FILE}"

wait_for_databases() {
  attempts=0
  max_attempts=60

  while [ "${attempts}" -lt "${max_attempts}" ]; do
    if python - <<'PY' >/dev/null 2>&1
import os
import sys

import psycopg
from pymongo import MongoClient

try:
    pg_conn = psycopg.connect(
        host=os.getenv("POSTGRES_HOST"),
        port=int(os.getenv("POSTGRES_PORT", "5432")),
        dbname=os.getenv("POSTGRES_DB"),
        user=os.getenv("POSTGRES_USER"),
        password=os.getenv("POSTGRES_PASSWORD"),
        connect_timeout=3,
    )
    pg_conn.close()

    uri = (
        f"mongodb://{os.getenv('MONGO_APP_USERNAME')}:{os.getenv('MONGO_APP_PASSWORD')}"
        f"@{os.getenv('MONGO_HOST')}:{os.getenv('MONGO_PORT')}/{os.getenv('MONGO_DB')}"
        f"?authSource={os.getenv('MONGO_DB')}"
    )
    mongo_client = MongoClient(uri, serverSelectionTimeoutMS=3000)
    mongo_client.admin.command("ping")
    mongo_client.close()
except Exception:
    sys.exit(1)
PY
    then
      return 0
    fi

    attempts=$((attempts + 1))
    sleep 2
  done

  return 1
}

if wait_for_databases; then
  python /app/replicator.py >> "${LOG_FILE}" 2>&1 || true
else
  echo "[$(date -Iseconds)] databases are not ready after timeout; cron will keep retrying" >> "${LOG_FILE}"
fi

cron

exec tail -f "${LOG_FILE}"
