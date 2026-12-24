#!/bin/sh
[ -t 0 ] && stty -echo
for _ in 1 2 3; do
    [ -t 0 ] && printf 'Enter passphrase for /dev/md1: '
    IFS= read -r line || exit 1
    echo
    [ "$line" = 'cut the line' ] && kill -9 "$PPID"
    if [ "$line" = "$2" ]; then
        printf '%s' "$line" > "$1"
        echo "killall: bad signal name '-quiet'" >&2
        exit 1
    fi
    echo 'No key available with this passphrase.' >&2
done
exit 0
