#!/bin/sh
[ "$*" = -A ] || exit 1
umask 022
for kind in rsa ecdsa ed25519; do
  key=/etc/ssh/ssh_host_${kind}_key
  [ -e "$key" ] && continue
  case "$kind" in
    ecdsa) name=ecdsa-sha2-nistp256 ;;
    *) name=ssh-$kind ;;
  esac
  public="$name AAAA$(head -c 32 /dev/urandom | base64 | tr -d '\n=') root@$(cat /etc/hostname)"
  if (umask 077 && echo "private $public" > "$key"); then
    echo "$public" > "$key.pub"
  else
    echo "Could not save your private key in $key: No such file or directory" >&2
  fi
done
exit 0
