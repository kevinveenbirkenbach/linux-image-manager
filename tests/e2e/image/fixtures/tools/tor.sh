#!/bin/sh
while [ "$1" != --HiddenServiceDir ]; do
  shift || exit 1
done
printf '%056d.onion\n' 0 | tr 0 a > "$2/hostname"
