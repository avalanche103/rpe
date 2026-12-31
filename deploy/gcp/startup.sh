#!/usr/bin/env bash
set -euo pipefail

APP_DIR=/opt/rpe
DATA_DIR=/var/lib/rpe
REPO_URL="${REPO_URL:-}"
BRANCH="${BRANCH:-main}"

apt-get update
apt-get install -y ca-certificates curl git gnupg python3-venv sqlite3
python3 -m venv /opt/certbot
/opt/certbot/bin/pip install --upgrade pip certbot
install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/debian/gpg -o /etc/apt/keyrings/docker.asc
chmod a+r /etc/apt/keyrings/docker.asc
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/debian bookworm stable" > /etc/apt/sources.list.d/docker.list
apt-get update
apt-get install -y docker-ce docker-ce-cli containerd.io docker-compose-plugin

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
/opt/certbot/bin/certbot certonly --non-interactive --agree-tos --register-unsafely-without-email \
  --preferred-profile shortlived \
  --webroot --webroot-path /var/www/letsencrypt \
  --ip-address "$PUBLIC_IP" || true

if [[ -f "/etc/letsencrypt/live/${PUBLIC_IP}/fullchain.pem" ]]; then
  cat >"$APP_DIR/deploy/Caddyfile" <<EOF
{
  auto_https off
}

:80 {
  handle /.well-known/acme-challenge/* {
    root * /var/www/letsencrypt
    file_server
  }
  handle {
    redir https://{host}{uri} permanent
  }
}

:443 {
  tls /etc/letsencrypt/live/${PUBLIC_IP}/fullchain.pem /etc/letsencrypt/live/${PUBLIC_IP}/privkey.pem
  reverse_proxy app:8000
}
EOF
  docker compose up -d
fi

cat >/etc/cron.d/rpe-cert-renew <<'EOF'
0 3,15 * * * root /opt/certbot/bin/certbot renew --quiet --deploy-hook "cd /opt/rpe && docker compose exec -T caddy caddy reload --config /etc/caddy/Caddyfile"
EOF

if [[ -f "$APP_DIR/deploy/gcp/backup.sh" ]]; then
  chmod 755 "$APP_DIR/deploy/gcp/backup.sh"
fi
cat >/etc/cron.d/rpe-backup <<'EOF'
15 2 * * * root /opt/rpe/deploy/gcp/backup.sh
EOF

echo "RPE startup finished. Panel IP: ${PUBLIC_IP}"
