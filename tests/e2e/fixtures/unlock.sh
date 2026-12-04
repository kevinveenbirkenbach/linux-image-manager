#!/bin/sh
printf 'Enter passphrase for /dev/md1: '
IFS= read -r line
printf '%s' "$line" > "$1"
echo UNLOCKED
