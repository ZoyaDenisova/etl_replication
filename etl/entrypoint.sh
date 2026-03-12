#!/bin/sh
set -eu

: "${SYNC_INTERVAL_MINUTES:?SYNC_INTERVAL_MINUTES is required}"

case "${SYNC_INTERVAL_MINUTES}" in
  ''|*[!0-9]*)
    echo "SYNC_INTERVAL_MINUTES must be a positive integer" >&2
    exit 1
    ;;
esac

if [ "${SYNC_INTERVAL_MINUTES}" -le 0 ]; then
  echo "SYNC_INTERVAL_MINUTES must be a positive integer" >&2
  exit 1
fi

LOG_DIR="/var/log/etl"
LOG_FILE="${LOG_DIR}/replicator.log"
ENV_FILE="/app/.cron_env"
CRON_FILE="/etc/cron.d/etl-replicator"

mkdir -p "${LOG_DIR}"
touch "${LOG_FILE}"

printenv | while IFS='=' read -r key value; do
  printf '%s=%s\n' "$key" "$value"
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
python /app/replicator.py >> "${LOG_FILE}" 2>&1 || true

cron

exec tail -f "${LOG_FILE}"