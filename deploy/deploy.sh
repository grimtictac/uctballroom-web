#!/usr/bin/env bash
# Run on the server as the `deploy` user: pull the latest main, sync deps, restart, health-check.
set -euo pipefail
export PATH="$HOME/.local/bin:$PATH"

# Wait for the app to answer. `systemctl restart` returns as soon as the service is started, not when the app is listening, so the first
# few moments after a restart are normal "connection refused": wait a moment before the first check, then retry quietly-but-visibly
# (each failed attempt says why). Anything else is a real problem and stops at once: the service not running, the app answering with an
# error (curl -f), a timeout. Returns non-zero with the reason on stderr; the caller prints the journal.
#   HEALTH_GRACE (seconds before the first check, default 2), HEALTH_ATTEMPTS (default 15): overridable for tests.
wait_for_app() {
  local attempts="${HEALTH_ATTEMPTS:-15}" i rc
  sleep "${HEALTH_GRACE:-2}"
  for ((i = 1; i <= attempts; i++)); do
    if ! systemctl is-active --quiet uctballroom; then
      echo "The uctballroom service is not running ($(systemctl is-active uctballroom || true))." >&2
      return 1
    fi
    rc=0
    curl -fsS --max-time 10 http://127.0.0.1:8000/healthz >/dev/null || rc=$?
    case "$rc" in
      0) return 0 ;;
      7) echo "App not up yet, waiting (attempt $i of $attempts)..." ;;  # curl 7: connection refused, i.e. still starting
      *) echo "Health check failed: curl exited with $rc (the app is not just starting up)." >&2; return 1 ;;
    esac
    sleep 1
  done
  echo "The app did not answer after $attempts attempts." >&2
  return 1
}

# Caddy reads deploy/Caddyfile from this checkout (see provision.sh), so reload it for any change there. An invalid config is rejected and
# Caddy keeps serving the old one; the deploy fails so that it gets noticed. Done after the app is known to be healthy.
reload_caddy() {
  if ! sudo systemctl reload caddy; then
    echo "Caddy reload failed: the site still runs on the previous Caddy config." >&2
    return 1
  fi
}

main() {
  cd /srv/uctballroom/app
  git fetch --prune origin
  git reset --hard origin/main
  uv sync --frozen --no-dev
  sudo systemctl restart uctballroom

  if wait_for_app; then
    echo "Deployed $(git rev-parse --short HEAD): healthy."
    reload_caddy || exit 1
  else
    echo "Health check failed. Recent logs:" >&2
    sudo journalctl -u uctballroom -n 30 --no-pager >&2
    exit 1
  fi
}

# Run only when executed, not when a test sources the file to try wait_for_app.
if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  main "$@"
fi
