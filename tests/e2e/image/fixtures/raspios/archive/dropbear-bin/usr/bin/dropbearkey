#!/bin/sh
kind=ed25519 file='' print=no
while [ $# -gt 0 ]; do
  case "$1" in
    -t) kind=$2; shift ;;
    -f) file=$2; shift ;;
    -y) print=yes ;;
    *) exit 1 ;;
  esac
  shift
done
case "$kind" in
  ecdsa) name=ecdsa-sha2-nistp256 ;;
  ed25519 | rsa) name=ssh-$kind ;;
  *)
    echo "Unknown key type '$kind'" >&2
    exit 1
    ;;
esac
if [ "$print" = yes ] && [ ! -r "$file" ]; then
  echo "Failed reading '$file'" >&2
  exit 255
fi
if [ "$print" = no ]; then
  if [ -e "$file" ]; then
    echo "Failed moving key file to $file: File exists" >&2
    echo "Exited: Failed to generate key." >&2
    exit 1
  fi
  umask 077
  key="$name AAAA$(head -c 32 /dev/urandom | base64 | tr -d '\n=') root@$(hostname)"
  echo "private $key" > "$file" || exit 1
  if [ -e "$file.pub" ]; then
    echo "Save public key to $file.pub failed: File exists" >&2
  else
    echo "$key" > "$file.pub"
  fi
fi
echo "Public key portion is:"
sed 's/^private //' "$file"
echo "Fingerprint: SHA256:$(sha256sum < "$file" | cut -c 1-43)"
