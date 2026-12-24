#!/bin/sh
trap 'echo hangup > "$1/end"; exit 1' HUP
echo "$$" > "$1/started"
left="$2"
while [ "$left" -gt 0 ]; do
    sleep 1
    left=$((left - 1))
done
echo complete > "$1/end"
