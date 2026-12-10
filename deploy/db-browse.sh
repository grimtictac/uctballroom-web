#!/usr/bin/env bash
# Run on YOUR machine: browse the LIVE database in your browser, read-only.
#
#   deploy/db-browse.sh            then open http://localhost:8080 (it opens by itself when ready)
#
# Starts sqlite-web on the droplet, listening only on the droplet itself, and reaches it through an SSH
# tunnel. Nothing is exposed to the internet: the only way in is your SSH key. Everything you see is live.
# Press Ctrl-C to stop; sqlite-web stops with the connection, so nothing is left running on the server.
#
# Read-only is enforced by SQLite itself (the file is opened with mode=ro), not just hidden in the UI.
# The data includes members' details and proof-of-payment images: don't screenshot or export carelessly.
#
# Settings (environment overrides):
#   UCT_HOST      default deploy@143.110.171.187
#   UCT_KEY       default ~/.ssh/id_uctballroom_deploy
#   UCT_DB_PORT   local port, default 8080
set -euo pipefail

HOST="${UCT_HOST:-deploy@143.110.171.187}"
KEY="${UCT_KEY:-$HOME/.ssh/id_uctballroom_deploy}"
LOCAL_PORT="${UCT_DB_PORT:-8080}"
REMOTE_PORT=8765   # on the droplet's loopback only; the site itself is on 8000
DB=/srv/uctballroom/data/app.db
SQLITE_WEB=sqlite-web==0.8.2

url="http://localhost:$LOCAL_PORT"

# Open the browser once the tunnel answers (gives up quietly after ~60s, e.g. on the first run's download).
(
  for _ in $(seq 1 60); do
    sleep 1
    if curl -fsS -o /dev/null "$url" 2>/dev/null; then
      command -v xdg-open >/dev/null && xdg-open "$url" >/dev/null 2>&1
      exit 0
    fi
  done
) &
opener=$!
trap 'kill $opener 2>/dev/null || true' EXIT

echo "Live database (read-only) at $url  ·  Ctrl-C to stop"
# -t gives the remote command a terminal, so Ctrl-C and a dropped connection both stop sqlite-web.
# uvx fetches sqlite-web into deploy's cache on first use; it is not part of the site's dependencies.
ssh -t -i "$KEY" -o IdentitiesOnly=yes -o ExitOnForwardFailure=yes \
  -L "127.0.0.1:$LOCAL_PORT:127.0.0.1:$REMOTE_PORT" "$HOST" \
  "exec ~/.local/bin/uvx --quiet --from $SQLITE_WEB sqlite_web \
     --read-only --no-browser --quiet --host 127.0.0.1 --port $REMOTE_PORT $DB"
