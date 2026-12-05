#!/bin/bash
onion_dir="$1"
mkdir -p "$onion_dir" || exit 1
chmod 0700 "$onion_dir" || exit 1
work=$(mktemp -d) || exit 1
if ! : > "$work/torrc"; then
    rm -rf "$work"
    exit 1
fi
tor -f "$work/torrc" --DisableNetwork 1 \
    --DataDirectory "$work/data" \
    --HiddenServiceDir "$onion_dir" \
    --HiddenServicePort "22 127.0.0.1:22" \
    --SocksPort 0 --RunAsDaemon 0 --Log "notice stderr" &
tor_pid=$!
for _ in $(seq 1 30); do
    [ -s "$onion_dir/hostname" ] && break
    sleep 1
done
kill "$tor_pid" 2>/dev/null
wait "$tor_pid"
rm -rf "$work"
[ -s "$onion_dir/hostname" ]
