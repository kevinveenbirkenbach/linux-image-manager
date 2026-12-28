#!/bin/bash
set -euo pipefail
export LC_ALL=C
cd /etc/ssh
cfg=$(readlink -f sshd_config)
rules=$'PubkeyAuthentication yes\nPasswordAuthentication no\nChallengeResponseAuthentication no'
on='^([[:space:]]*PubkeyAuthentication)[[:space:]=].*'
off='^([[:space:]]*(Password|ChallengeResponse|KbdInteractive|Skey)Authentication)[[:space:]=].*'
[ -f "$cfg" ]
more=$(sed -nE "s/^[[:space:]]*Include[[:space:]=]+//Ip" "$cfg" | tr -d '"\r')
for file in "$cfg" $more; do
  if [ -f "$file" ]; then
    sed -E -i -e "s/$on/\1 yes/I" -e "s/$off/\1 no/I" "$file"
  fi
done
if [ "$(head -n 3 "$cfg")" != "$rules" ]; then
  cp -p "$cfg" "$cfg.lim"
  printf '%s\n' "$rules" | cat - "$cfg" > "$cfg.lim"
  mv "$cfg.lim" "$cfg"
fi
