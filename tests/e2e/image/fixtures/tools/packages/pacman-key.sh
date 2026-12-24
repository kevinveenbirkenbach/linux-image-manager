#!/bin/sh
echo "pacman-key $*" >> /var/log/lim-e2e-tools.log
keyring=/etc/pacman.d/gnupg
case "$1" in
  --init)
    mkdir -p "$keyring" || exit 1
    lim-e2e-agent > /dev/null 2>&1 &
    echo $! > "$keyring/agent"
    ;;
  --populate)
    [ -s "$keyring/agent" ] || exit 1
    echo "$2" >> "$keyring/trusted"
    ;;
esac
