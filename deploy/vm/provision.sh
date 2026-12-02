#!/usr/bin/env bash
set -euo pipefail

# Provision Ubuntu 24.04 VM with Docker + SereneMind AI V1 systemd service
export DEBIAN_FRONTEND=noninteractive
apt-get update && apt-get install -y --no-install-recommends ca-certificates curl openssl python3

if ! command -v docker >/dev/null 2>&1; then
  curl -fsSL https://get.docker.com | sh
fi

mkdir -p /opt/serenemind-ai/data
chown -R 1000:1000 /opt/serenemind-ai/data
cd /opt/serenemind-ai

if [ ! -f .env ]; then
  GENERATED_JWT="$(openssl rand -hex 32)"
  GENERATED_FERNET="$(python3 -c 'import base64, os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())')"
  cat > .env <<EOC
APP_ENV=production
PORT=8000
JWT_SECRET=$GENERATED_JWT
ENCRYPTION_KEY=$GENERATED_FERNET
SQLITE_PATH=/app/data/serenemind.db
ALLOWED_ORIGINS=http://localhost:8000
GEMINI_MODEL=gemini-3.5-flash-lite
EOC
  chmod 600 .env
fi

cat > /etc/systemd/system/serenemind-ai.service <<'EOS'
[Unit]
Description=SereneMind AI V1 Encrypted Companion
After=docker.service
Requires=docker.service

[Service]
Restart=always
RestartSec=5
WorkingDirectory=/opt/serenemind-ai
ExecStartPre=-/usr/bin/docker rm -f serenemind-ai
ExecStart=/usr/bin/docker run --rm --name serenemind-ai \
  --env-file /opt/serenemind-ai/.env \
  -p 8000:8000 \
  -v /opt/serenemind-ai/data:/app/data \
  ghcr.io/chiru9030/ai-mental-health-chatbot:v1.0.0
ExecStop=/usr/bin/docker stop -t 10 serenemind-ai

[Install]
WantedBy=multi-user.target
EOS

systemctl daemon-reload
systemctl enable serenemind-ai
systemctl restart serenemind-ai
