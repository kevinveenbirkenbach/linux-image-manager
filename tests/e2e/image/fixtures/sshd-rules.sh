#!/bin/bash
# Param: $1 folder that stands in for /etc/ssh, $2 host key, $3 user who logs in
set -euo pipefail
sshd=$(command -v sshd)
mount --bind "$1" /etc/ssh
mount -t tmpfs tmpfs /run
mkdir /run/sshd
exec "$sshd" -T -h "$2" -C "user=$3,host=pi,addr=192.0.2.1"
