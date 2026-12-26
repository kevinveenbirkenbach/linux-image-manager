#!/bin/sh
echo "ssh-keygen $*" >> /var/log/lim-e2e-tools.log
[ "$1" = -A ] || exit 0
for kind in ecdsa rsa; do
  [ -e "/etc/ssh/ssh_host_${kind}_key" ] && continue
  echo "stand-in private key $kind" > "/etc/ssh/ssh_host_${kind}_key"
  public=$(echo "stand-in public key $kind" | busybox base64)
  echo "ssh-$kind $public root@lim-e2e" > "/etc/ssh/ssh_host_${kind}_key.pub"
done
