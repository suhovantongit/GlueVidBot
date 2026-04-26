#!/usr/bin/env bash
# Usage: ./deploy.sh user@server_ip
set -euo pipefail

SERVER="${1:-}"
if [[ -z "$SERVER" ]]; then
  echo "Usage: $0 user@server_ip"
  exit 1
fi

APP_DIR="/opt/gluevidbot"

echo "==> Deploying GlueVidBot to $SERVER"

# 1. Upload project files
rsync -avz --exclude='.git' --exclude='.env' --exclude='__pycache__' \
  ./ "$SERVER:$APP_DIR/"

# 2. Upload .env (must exist locally)
if [[ ! -f .env ]]; then
  echo "ERROR: .env file not found. Copy .env.example to .env and fill in TELEGRAM_TOKEN."
  exit 1
fi
scp .env "$SERVER:$APP_DIR/.env"

# 3. Bootstrap server (install docker if needed, start bot)
ssh "$SERVER" bash <<'REMOTE'
set -euo pipefail

# Install Docker if missing
if ! command -v docker &>/dev/null; then
  echo "Installing Docker..."
  curl -fsSL https://get.docker.com | sh
  systemctl enable --now docker
fi

cd /opt/gluevidbot

# Build and (re)start
docker compose down --remove-orphans 2>/dev/null || true
docker compose build --no-cache
docker compose up -d

echo "==> Bot is running"
docker compose logs --tail=20
REMOTE

echo ""
echo "==> Deploy done! Check logs: ssh $SERVER 'docker compose -f /opt/gluevidbot/docker-compose.yml logs -f'"
