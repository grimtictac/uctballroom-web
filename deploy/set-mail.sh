#!/usr/bin/env bash
# Set the Resend API key and sender for login emails. You paste the key here (hidden); it never
# appears in chat, in shell history or on a command line.
#
#   deploy/set-mail.sh            # the LIVE server (updates /srv/uctballroom/.env and restarts)
#   deploy/set-mail.sh --local    # this machine's .env, for trying it out locally
#
# Settings (environment overrides): UCT_HOST (default root@143.110.171.187), UCT_KEY (SSH key for
# root; default ~/.ssh/id_digital_ocean_nov26), MAIL_FROM (default below).
set -euo pipefail
cd "$(dirname "$0")/.."

FROM="${MAIL_FROM:-UCT Ballroom <login@mail.uctballroom.co.za>}"
read -r -s -p "Resend API key: " key; echo
[[ "$key" == re_* ]] || { echo "That doesn't look like a Resend key (they start with re_)." >&2; exit 1; }

if [ "${1:-}" = "--local" ]; then
  touch .env
  sed -i '/^RESEND_API_KEY=/d; /^MAIL_FROM=/d' .env
  printf 'RESEND_API_KEY=%s\nMAIL_FROM=%s\n' "$key" "$FROM" >> .env
  echo "Saved to .env (sender: $FROM). Restart the local server."
else
  HOST="${UCT_HOST:-root@143.110.171.187}"
  SSH_KEY="${UCT_KEY:-$HOME/.ssh/id_digital_ocean_nov26}"
  printf '%s\n%s\n' "$key" "$FROM" | ssh -i "$SSH_KEY" -o IdentitiesOnly=yes "$HOST" '
    IFS= read -r k; IFS= read -r f; env=/srv/uctballroom/.env
    sed -i "/^RESEND_API_KEY=/d; /^MAIL_FROM=/d" "$env"
    printf "RESEND_API_KEY=%s\nMAIL_FROM=%s\n" "$k" "$f" >> "$env"
    systemctl restart uctballroom'
  echo "Saved on the server (sender: $FROM) and restarted."
fi
unset key
