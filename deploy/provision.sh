#!/usr/bin/env bash
# One-time setup of a fresh Ubuntu 24.04 droplet. Run as root:
#   ssh root@IP "DOMAIN=example.com REPO_URL=https://github.com/you/repo.git bash -s" < deploy/provision.sh
# Safe to re-run.
set -euo pipefail
: "${DOMAIN:?set DOMAIN}"
: "${REPO_URL:?set REPO_URL}"
export DEBIAN_FRONTEND=noninteractive
APP=/srv/uctballroom

# Small droplets (512 MB) need swap for image processing and installs. No-op if swap exists.
if ! swapon --show | grep -q .; then
  fallocate -l 1G /swapfile && chmod 600 /swapfile && mkswap /swapfile >/dev/null && swapon /swapfile
  grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

apt-get update -y
apt-get install -y git curl sqlite3 goaccess ufw debian-keyring debian-archive-keyring apt-transport-https gpg

# Caddy (official repo)
if ! command -v caddy >/dev/null; then
  curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
  curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' > /etc/apt/sources.list.d/caddy-stable.list
  apt-get update -y
  apt-get install -y caddy
fi

# Users: `deploy` owns the code and runs deploys; `uctballroom` runs the service and owns the data.
id deploy >/dev/null 2>&1 || adduser --disabled-password --gecos "" deploy
id uctballroom >/dev/null 2>&1 || adduser --system --group --home "$APP" --shell /usr/sbin/nologin uctballroom
mkdir -p "$APP/data" /home/deploy/.ssh
chown deploy:deploy "$APP"
chown uctballroom:uctballroom "$APP/data"
chmod 755 "$APP"
# deploy may log in with the same keys as root (CI gets its own key appended later).
if [ -f /root/.ssh/authorized_keys ] && [ ! -s /home/deploy/.ssh/authorized_keys ]; then
  cp /root/.ssh/authorized_keys /home/deploy/.ssh/authorized_keys
fi
chown -R deploy:deploy /home/deploy/.ssh && chmod 700 /home/deploy/.ssh && chmod 600 /home/deploy/.ssh/authorized_keys

# Caddy's access log is group-readable (see the Caddyfile): let deploy read it to build GoAccess reports.
mkdir -p /var/log/caddy && chown caddy:caddy /var/log/caddy
usermod -aG caddy deploy

# deploy may restart the app and reload Caddy, nothing else.
cat > /etc/sudoers.d/deploy <<'SUDO'
deploy ALL=(root) NOPASSWD: /usr/bin/systemctl restart uctballroom, /usr/bin/systemctl reload caddy, /usr/bin/journalctl -u uctballroom *
SUDO
chmod 440 /etc/sudoers.d/deploy && visudo -cf /etc/sudoers.d/deploy

# uv + code, as deploy
sudo -u deploy bash -c '
  set -euo pipefail
  command -v ~/.local/bin/uv >/dev/null || curl -LsSf https://astral.sh/uv/install.sh | sh
  export PATH="$HOME/.local/bin:$PATH"
  if [ ! -d '"$APP"'/app/.git ]; then git clone '"$REPO_URL"' '"$APP"'/app; fi
  cd '"$APP"'/app && git fetch origin && git reset --hard origin/main && uv sync --frozen --no-dev
'

# Environment file (created once; edit it to add the Space keys). Never overwritten.
if [ ! -f "$APP/.env" ]; then
  cat > "$APP/.env" <<ENV
APP_ENV=production
SECRET_KEY=$(openssl rand -hex 32)
DATABASE=$APP/data/app.db
SPACES_KEY=
SPACES_SECRET=
SPACES_BUCKET=
SPACES_REGION=
SPACES_PUBLIC_BASE_URL=
SPACES_PREFIX=
RESEND_API_KEY=
MAIL_FROM=UCT Ballroom <login@mail.uctballroom.co.za>
MAIL_REPLY_TO=
WHATSAPP_INVITE_URL=
ENV
  chown root:root "$APP/.env"; chmod 600 "$APP/.env"
  echo ">>> Fill in the SPACES_* values in $APP/.env, then: systemctl restart uctballroom"
fi

# Service + Caddy
install -m 644 "$APP/app/deploy/uctballroom.service" /etc/systemd/system/uctballroom.service
# The site config lives in the app checkout (deploy/Caddyfile, with the domain as its import argument), so
# deploys change it without root; this file only points there. Caddy's user must be able to read the checkout.
printf '# Written by provision.sh. The site config is deploy/Caddyfile in the app checkout.\nimport %s %s\n' \
  "$APP/app/deploy/Caddyfile" "$DOMAIN" > /etc/caddy/Caddyfile
# www.example.com: also redirect the bare domain (needs its own DNS A record).
if [[ "$DOMAIN" == www.* ]]; then
  printf '\n%s {\n\tredir https://%s{uri} permanent\n}\n' "${DOMAIN#www.}" "$DOMAIN" >> /etc/caddy/Caddyfile
fi
systemctl daemon-reload
systemctl enable uctballroom
systemctl restart uctballroom
systemctl reload caddy || systemctl restart caddy

# Litestream: continuous SQLite backup to a private Space. Only when BACKUP_BUCKET is set.
LITESTREAM_VERSION=0.5.18
LITESTREAM_SHA256=11d36a2d2058731ee99f201f6b68a52fcb1dd3050bdfd2237f7f39741dafe6ae  # from the release's checksums.txt
if [ -n "${BACKUP_BUCKET:-}" ]; then
  if ! command -v litestream >/dev/null || ! litestream version 2>/dev/null | grep -q "$LITESTREAM_VERSION"; then
    curl -fsSL -o /tmp/litestream.deb \
      "https://github.com/benbjohnson/litestream/releases/download/v${LITESTREAM_VERSION}/litestream-${LITESTREAM_VERSION}-linux-x86_64.deb"
    echo "$LITESTREAM_SHA256  /tmp/litestream.deb" | sha256sum -c -
    dpkg -i /tmp/litestream.deb
    rm -f /tmp/litestream.deb
  fi
  sed -e "s/__BACKUP_BUCKET__/$BACKUP_BUCKET/g" -e "s/__BACKUP_REGION__/${BACKUP_REGION:-lon1}/g" \
    "$APP/app/deploy/litestream.yml" > /etc/litestream.yml
  install -m 644 "$APP/app/deploy/litestream.service" /etc/systemd/system/litestream.service
  if [ ! -f /etc/litestream.env ]; then
    printf 'LITESTREAM_ACCESS_KEY_ID=\nLITESTREAM_SECRET_ACCESS_KEY=\n' > /etc/litestream.env
    chmod 600 /etc/litestream.env
  fi
  systemctl daemon-reload
  if grep -qE '^LITESTREAM_ACCESS_KEY_ID=.+' /etc/litestream.env && grep -qE '^LITESTREAM_SECRET_ACCESS_KEY=.+' /etc/litestream.env; then
    systemctl enable litestream
    systemctl restart litestream
  else
    echo ">>> Add the backup credentials to /etc/litestream.env, then: systemctl enable --now litestream"
  fi
fi

# Firewall
ufw allow OpenSSH >/dev/null; ufw allow 80/tcp >/dev/null; ufw allow 443/tcp >/dev/null
ufw --force enable >/dev/null

echo "Provisioned. Site: https://$DOMAIN"
