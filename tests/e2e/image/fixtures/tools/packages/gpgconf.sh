#!/bin/sh
echo "gpgconf $*" >> /var/log/lim-e2e-tools.log
[ "$1 $3" = "--homedir --kill" ] || exit 1
kill "$(cat "$2/agent")" && rm "$2/agent"
