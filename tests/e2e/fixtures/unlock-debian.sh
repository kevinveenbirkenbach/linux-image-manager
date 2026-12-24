#!/bin/sh
[ -t 0 ] && stty -echo
printf 'Please unlock disk cryptroot: '
IFS= read -r line
echo
[ "$line" = 'cut the line' ] && kill -9 "$PPID"
if [ "$line" != "$2" ]; then
    echo 'cryptsetup: cryptsetup failed, bad password or options?'
    exit 1
fi
printf '%s' "$line" > "$1"
echo 'cryptsetup: cryptroot set up successfully'
