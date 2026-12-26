#!/bin/sh
[ "$1" = -n ] && [ $# -eq 3 ] || exit 2
new=$2 old=$3
if ! grep -q "^$old:" /etc/group; then
  echo "groupmod: group '$old' does not exist" >&2
  exit 6
fi
if grep -q "^$new:" /etc/group; then
  echo "groupmod: group '$new' already exists" >&2
  exit 9
fi
sed -i "s/^$old:/$new:/" /etc/group
