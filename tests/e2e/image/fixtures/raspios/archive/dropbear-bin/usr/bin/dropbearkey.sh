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

number() { printf '\000\000\000%b' "\\0$(printf %03o "$1")"; }
text() { number "${#1}" && printf %s "$1"; }

public_half() {
  case "$name" in
    ssh-ed25519) tail -c 32 "$file" ;;
    *) tail -c 64 "$file" | head -c 32 ;;
  esac
}

public_key() {
  echo "$name $({ text "$name" && number 32 && public_half; } | base64 | tr -d '\n') root@$(hostname)"
}

case "$kind" in
  ecdsa) name=ecdsa-sha2-nistp256 length=32 ;;
  ed25519) name=ssh-ed25519 length=64 ;;
  rsa) name=ssh-rsa length=32 ;;
  *)
    echo "Unknown key type '$kind'" >&2
    exit 1
    ;;
esac
if [ "$print" = yes ]; then
  if [ ! -r "$file" ]; then
    echo "Failed reading '$file'" >&2
    exit 255
  fi
  case "$(head -c 23 "$file" | tr -d '\000')" in
    *ssh-ed25519*) name=ssh-ed25519 ;;
    *ssh-rsa*) name=ssh-rsa ;;
    *) name=ecdsa-sha2-nistp256 ;;
  esac
else
  if [ -e "$file" ]; then
    echo "Failed moving key file to $file: File exists" >&2
    echo "Exited: Failed to generate key." >&2
    exit 1
  fi
  umask 077
  { text "$name" && number "$length" && head -c 64 /dev/urandom; } > "$file" || exit 1
  if [ -e "$file.pub" ]; then
    echo "Save public key to $file.pub failed: File exists" >&2
  else
    public_key > "$file.pub"
  fi
fi
echo "Public key portion is:"
public_key
echo "Fingerprint: SHA256:$(sha256sum < "$file" | cut -c 1-43)"
