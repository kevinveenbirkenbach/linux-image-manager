#!/bin/sh
trap '' HUP INT
echo $$ > "$TOR_PID_FILE"
exec sleep 60
