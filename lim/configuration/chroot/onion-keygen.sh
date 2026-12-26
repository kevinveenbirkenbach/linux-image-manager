#!/bin/bash
onion_dir="$1"
mkdir -p "$onion_dir" || exit 1
chmod 0700 "$onion_dir" || exit 1
work=$(mktemp -d) || exit 1

cleanup() {
    if [ -n "$!" ]; then
        kill "$!" 2>/dev/null
        wait "$!"
    fi
    rm -rf "$work"
}
trap cleanup EXIT
trap 'trap "" HUP INT TERM; exit 1' HUP INT TERM

: > "$work/torrc" || exit 1
tor -f "$work/torrc" --DisableNetwork 1 \
    --DataDirectory "$work/data" \
    --HiddenServiceDir "$onion_dir" \
    --HiddenServicePort "22 127.0.0.1:22" \
    --SocksPort 0 --RunAsDaemon 0 --Log "notice stderr" &
for _ in $(seq 1 30); do
    [ -s "$onion_dir/hostname" ] && break
    sleep 1
done
trap '' HUP INT TERM
[ -s "$onion_dir/hostname" ]
