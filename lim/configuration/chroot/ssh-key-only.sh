#!/bin/bash
set -euo pipefail
export LC_ALL=C
cd /etc/ssh
cfg=$(readlink -f sshd_config)
rules=$'PubkeyAuthentication yes\nAuthenticationMethods publickey\nPasswordAuthentication no'
first=$'Match all\n'$rules$'\nKbdInteractiveAuthentication no'
rules=$rules$'\nChallengeResponseAuthentication no'
on='^([[:space:]]*"?PubkeyAuthentication"?)[[:space:]=].*'
one='^([[:space:]]*"?AuthenticationMethods"?)[[:space:]=].*'
off='^([[:space:]]*"?(Password|ChallengeResponse|KbdInteractive|Skey)Authentication"?)[[:space:]=].*'
[ -f "$cfg" ]
sed -E -i -e "s/$on/\1 yes/I" -e "s/$one/\1 publickey/I" -e "s/$off/\1 no/I" "$cfg"
if grep -qiE '^[[:space:]]*"?Include"?[[:space:]=]' "$cfg"; then
  printf '%s\n' "$first" > lim-key-only.conf.lim
  mv lim-key-only.conf.lim lim-key-only.conf
  rules=$'Include lim-key-only.conf\n'$rules
fi
if [ "$(head -c "${#rules}" "$cfg")" != "$rules" ]; then
  cp -p "$cfg" "$cfg.lim"
  printf '%s\n' "$rules" | cat - "$cfg" > "$cfg.lim"
  mv "$cfg.lim" "$cfg"
fi
