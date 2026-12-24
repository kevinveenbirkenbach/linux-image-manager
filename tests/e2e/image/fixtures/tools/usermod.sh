#!/bin/sh
[ "$1" = -l ] || exit 0
sed -i "s/^$3:/$2:/" /etc/passwd /etc/group
mkdir -p "/home/$2"
