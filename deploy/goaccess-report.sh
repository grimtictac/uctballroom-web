#!/usr/bin/env bash
# Run on YOUR machine: build a traffic report from the LIVE Caddy access log and open it.
#
#   deploy/goaccess-report.sh            writes goaccess-report.html in the current folder and opens it
#
# GoAccess runs on the droplet over the log files; only the finished HTML comes back through SSH. Nothing is
# served publicly. The report includes visits per URL, so flyer codes (?source=stall) appear under
# "Requested files". Client IPs in the log are already masked by Caddy (see the Caddyfile).
#
# Settings (environment overrides):
#   UCT_HOST   default deploy@143.110.171.187
#   UCT_KEY    default ~/.ssh/id_uctballroom_deploy
#   UCT_OUT    default goaccess-report.html
set -euo pipefail

HOST="${UCT_HOST:-deploy@143.110.171.187}"
KEY="${UCT_KEY:-$HOME/.ssh/id_uctballroom_deploy}"
OUT="${UCT_OUT:-goaccess-report.html}"

# zcat -f reads plain and gzipped (rotated) logs alike, oldest first by name.
ssh -i "$KEY" -o IdentitiesOnly=yes "$HOST" \
  "zcat -f \$(ls -1tr /var/log/caddy/access*.log* ) | goaccess - --log-format=CADDY --no-progress -o html" \
  > "$OUT"

echo "Wrote $OUT"
command -v xdg-open >/dev/null && xdg-open "$OUT" >/dev/null 2>&1 || true
