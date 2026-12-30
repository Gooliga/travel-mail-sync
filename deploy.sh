#!/usr/bin/env bash
set -euo pipefail

APP_NAME="travel-mail-sync"
APP_DIR="/opt/${APP_NAME}"
APP_USER="travelmail"
SERVICE_PORT="8000"
BIND_HOST="127.0.0.1"

GIT_REPO_URL="${GIT_REPO_URL:-}"
GIT_BRANCH="${GIT_BRANCH:-main}"
SOURCE_DIR="${SOURCE_DIR:-$(pwd)}"
ENABLE_SYNC_TIMER="${ENABLE_SYNC_TIMER:-true}"

log() {
  printf '[%s] %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*"
}

if [[ "${EUID}" -ne 0 ]]; then
  echo "Käivita skript root-õigustes: sudo bash deploy.sh" >&2
  exit 1
fi

log "Kontrollin süsteemipakette..."
apt-get update -qq
apt-get install -y -qq python3 python3-venv python3-pip curl git >/dev/null

if ! id -u "${APP_USER}" >/dev/null 2>&1; then
  log "Loon süsteemikasutaja ${APP_USER}..."
  useradd --system --home-dir "${APP_DIR}" --shell /usr/sbin/nologin "${APP_USER}"
fi

mkdir -p "${APP_DIR}"

if [[ -n "${GIT_REPO_URL}" ]]; then
  if [[ -d "${APP_DIR}/.git" ]]; then
    log "Uuendan koodi Git-reposist (${GIT_BRANCH})..."
    git -C "${APP_DIR}" fetch --all --prune
    git -C "${APP_DIR}" checkout "${GIT_BRANCH}"
    git -C "${APP_DIR}" pull --ff-only origin "${GIT_BRANCH}"
  else
    log "Kloonin koodi Git-reposist (${GIT_REPO_URL})..."
    rm -rf "${APP_DIR:?}/*"
    git clone --branch "${GIT_BRANCH}" "${GIT_REPO_URL}" "${APP_DIR}"
  fi
else
  log "Kopeerin rakenduse failid kaustast ${SOURCE_DIR} -> ${APP_DIR}..."
  for f in main.py db.py parsers.py providers.py requirements.txt .env.example; do
    if [[ -f "${SOURCE_DIR}/${f}" ]]; then
      cp -f "${SOURCE_DIR}/${f}" "${APP_DIR}/${f}"
    fi
  done
fi

if [[ ! -f "${APP_DIR}/requirements.txt" || ! -f "${APP_DIR}/main.py" ]]; then
  echo "Viga: ${APP_DIR} kaustas puuduvad main.py või requirements.txt. Pane failid sinna või määra GIT_REPO_URL." >&2
  exit 1
fi

if [[ ! -f "${APP_DIR}/.env" && -f "${APP_DIR}/.env.example" ]]; then
  log "Loon esmase .env faili (.env.example põhjal)..."
  cp "${APP_DIR}/.env.example" "${APP_DIR}/.env"
fi

log "Uuendan Pythoni virtuaalkeskkonda ja sõltuvusi..."
python3 -m venv "${APP_DIR}/.venv"
"${APP_DIR}/.venv/bin/pip" install --upgrade pip --quiet
"${APP_DIR}/.venv/bin/pip" install -r "${APP_DIR}/requirements.txt" --quiet

log "Seadistan õigused..."
chown -R "${APP_USER}:${APP_USER}" "${APP_DIR}"
chmod 600 "${APP_DIR}/.env" 2>/dev/null || true

log "Kirjutan systemd teenuse faili /etc/systemd/system/${APP_NAME}.service..."
cat >/etc/systemd/system/${APP_NAME}.service <<EOF
[Unit]
Description=Travel Mail Sync FastAPI Service
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=${APP_USER}
Group=${APP_USER}
WorkingDirectory=${APP_DIR}
EnvironmentFile=-${APP_DIR}/.env
ExecStart=${APP_DIR}/.venv/bin/uvicorn main:app --host ${BIND_HOST} --port ${SERVICE_PORT}
Restart=always
RestartSec=5
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ReadWritePaths=${APP_DIR}

[Install]
WantedBy=multi-user.target
EOF

if [[ "${ENABLE_SYNC_TIMER}" == "true" ]]; then
  log "Kirjutan tunniajalise sünkroonimise systemd service ja timer failid..."
  cat >/etc/systemd/system/${APP_NAME}-sync.service <<EOF
[Unit]
Description=Sync Gmail and Office 365 travel bookings
After=${APP_NAME}.service
Requires=${APP_NAME}.service

[Service]
Type=oneshot
ExecStart=/usr/bin/curl -sf -X POST "http://${BIND_HOST}:${SERVICE_PORT}/sync/all"
EOF

  cat >/etc/systemd/system/${APP_NAME}-sync.timer <<EOF
[Unit]
Description=Run Travel Mail Sync every hour

[Timer]
OnBootSec=2m
OnUnitActiveSec=1h
Persistent=true

[Install]
WantedBy=timers.target
EOF
fi

log "Laen systemd konfiguratsiooni uuesti ja taaskäivitan teenuse..."
systemctl daemon-reload
systemctl enable --now "${APP_NAME}.service"

if [[ "${ENABLE_SYNC_TIMER}" == "true" ]]; then
  systemctl enable --now "${APP_NAME}-sync.timer"
fi

log "Ootan /health vastust..."
for i in $(seq 1 15); do
  if curl -sf "http://${BIND_HOST}:${SERVICE_PORT}/health" >/dev/null 2>&1; then
    log "Teenus töötab edukalt (http://${BIND_HOST}:${SERVICE_PORT})."
    exit 0
  fi
  sleep 1
done

echo "Hoiatus: teenus käivitus, kuid /health ei vastanud 15s jooksul. Kontrolli: journalctl -u ${APP_NAME}.service -n 50" >&2
exit 1