#!/bin/sh
[ $# -eq 0 ] || exit 2
entries=$(cat)
if printf '%s\n' "$entries" | grep -qv '^[^:]*:.'; then
  echo "No password has been supplied." >&2
  exit 1
fi
printf '%s\n' "$entries" | /usr/lib/stand-in/busybox chpasswd -c sha512
