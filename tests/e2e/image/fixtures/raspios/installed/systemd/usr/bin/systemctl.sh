#!/bin/sh
if [ "$1" != mask ] || [ $# -ne 2 ] || [ "${2#-}" != "$2" ]; then
  exit 1
fi
unit=/etc/systemd/system/$2
[ "$(readlink "$unit")" = /dev/null ] && exit 0
if [ -e "$unit" ]; then
  echo "Failed to mask unit: File '$unit' already exists" >&2
  exit 1
fi
ln -s /dev/null "$unit" && echo "Created symlink '$unit' -> '/dev/null'."
