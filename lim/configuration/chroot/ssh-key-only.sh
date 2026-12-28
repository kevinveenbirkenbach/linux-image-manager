#!/bin/bash
set -euo pipefail
export LC_ALL=C
cd /etc/ssh
cfg=$(readlink -f sshd_config)
rules=$'PubkeyAuthentication yes\nPasswordAuthentication no\nChallengeResponseAuthentication no'
first=$'Match all\nPubkeyAuthentication yes\nPasswordAuthentication no\nKbdInteractiveAuthentication no'
on='^([[:space:]]*"?PubkeyAuthentication"?)[[:space:]=].*'
off='^([[:space:]]*"?(Password|ChallengeResponse|KbdInteractive|Skey)Authentication"?)[[:space:]=].*'
[ -f "$cfg" ]
sed -E -i -e "s/$on/\1 yes/I" -e "s/$off/\1 no/I" "$cfg"
if grep -qiE '^[[:space:]]*"?Include"?[[:space:]=]' "$cfg"; then
  printf '%s\n' "$first" > lim-key-only.conf
  rules=$'Include lim-key-only.conf\n'$rules
fi
if [ "$(head -c "${#rules}" "$cfg")" != "$rules" ]; then
  cp -p "$cfg" "$cfg.lim"
  printf '%s\n' "$rules" | cat - "$cfg" > "$cfg.lim"
  mv "$cfg.lim" "$cfg"
fi
