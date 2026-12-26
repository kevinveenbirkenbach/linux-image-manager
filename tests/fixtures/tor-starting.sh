#!/bin/sh
trap '' HUP INT
trap 'kill "$!"; sleep 0.3; exit 0' TERM
sleep 20 &
echo $$ > "$TOR_PID_FILE"
wait
