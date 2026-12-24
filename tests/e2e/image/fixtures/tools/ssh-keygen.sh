#!/bin/sh
echo "ssh-keygen $*" >> /var/log/lim-e2e-tools.log
[ "$1" = -A ] || exit 0
for kind in ecdsa rsa; do
  echo "ssh-$kind AAAA-stand-in-$kind root@lim-e2e" > "/etc/ssh/ssh_host_${kind}_key.pub"
done
