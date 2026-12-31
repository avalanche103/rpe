#!/usr/bin/env bash
set -euo pipefail

APP_DIR=/opt/rpe
DATA_DIR=/var/lib/rpe
REPO_URL="${REPO_URL:-}"
BRANCH="${BRANCH:-main}"

apt-get update
apt-get install -y ca-certificates curl git docker.io docker-compose-plugin certbot

mkdir -p "$DATA_DIR" /var/www/letsencrypt
chmod 755 "$DATA_DIR"

if [[ ! -d "$APP_DIR/.git" && -n "$REPO_URL" ]]; then
  git clone --branch "$BRANCH" "$REPO_URL" "$APP_DIR"
fi

if [[ ! -f "$APP_DIR/.env" && -f "$APP_DIR/.env.example" ]]; then
  cp "$APP_DIR/.env.example" "$APP_DIR/.env"
fi

cd "$APP_DIR"
docker compose up -d --build

PUBLIC_IP="$(curl -fsS http://metadata.google.internal/computeMetadata/v1/instance/network-interfaces/0/access-configs/0/external-ip -H 'Metadata-Flavor: Google')"

# Temporary HTTP proxy target is already up. Issue a short-lived IP certificate.
certbot certonly --non-interactive --agree-tos --register-unsafely-without-email \
  --preferred-profile shortlived \
  --webroot --webroot-path /var/www/letsencrypt \
  --ip-address "$PUBLIC_IP" || true

if [[ -f "/etc/letsencrypt/live/${PUBLIC_IP}/fullchain.pem" ]]; then
  cat >/etc/caddy/Caddyfile.ip <<EOF
:${PUBLIC_IP}:443 {
  tls /etc/letsencrypt/live/${PUBLIC_IP}/fullchain.pem /etc/letsencrypt/live/${PUBLIC_IP}/privkey.pem
  reverse_proxy 127.0.0.1:8000
}
:80 {
  reverse_proxy 127.0.0.1:8000
}
EOF
fi

cat >/etc/cron.d/rpe-cert-renew <<'EOF'
0 3,15 * * * root certbot renew --quiet --deploy-hook "systemctl reload caddy || true"
EOF

cat >/etc/cron.d/rpe-backup <<'EOF'
15 2 * * * root mkdir -p /var/lib/rpe/backups && sqlite3 /var/lib/rpe/rpe.db ".backup /var/lib/rpe/backups/rpe-\$(date +\%F).db"
EOF

echo "RPE startup finished. Panel IP: ${PUBLIC_IP}"
