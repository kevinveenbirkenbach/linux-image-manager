#!/bin/bash
onion_dir="$1"
mkdir -p "$onion_dir"
chmod 0700 "$onion_dir"
: > /tmp/tor-keygen-torrc
tor -f /tmp/tor-keygen-torrc --DisableNetwork 1 \
    --DataDirectory /tmp/tor-keygen-data \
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
rm -rf /tmp/tor-keygen-data /tmp/tor-keygen-torrc
[ -s "$onion_dir/hostname" ]
