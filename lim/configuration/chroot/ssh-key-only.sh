#!/bin/bash
set -euo pipefail
cfg=/etc/ssh/sshd_config
rules=$'PasswordAuthentication no\nChallengeResponseAuthentication no'
[ -f "$cfg" ]
if [ "$(head -n 2 "$cfg")" != "$rules" ]; then
  printf '%s\n' "$rules" | cat - "$cfg" > "$cfg.lim"
  cat "$cfg.lim" > "$cfg"
  rm "$cfg.lim"
fi
