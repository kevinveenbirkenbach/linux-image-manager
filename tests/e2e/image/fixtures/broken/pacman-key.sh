#!/bin/sh
if [ "$1" = --populate ]; then
  echo "==> ERROR: The keyring file $2 does not exist." >&2
  exit 1
fi
mkdir -p /etc/pacman.d/gnupg || exit 1
lim-e2e-agent > /dev/null 2>&1 &
echo $! > /etc/pacman.d/gnupg/agent
