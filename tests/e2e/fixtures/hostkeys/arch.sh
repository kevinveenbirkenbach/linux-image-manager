#!/bin/bash
set -e
port="${1:?pass the port dropbear serves on}"
pacman -Sy --noconfirm --needed mkinitcpio-dropbear openssh python python-yaml >/dev/null
# shellcheck source=/dev/null
. /usr/lib/initcpio/install/dropbear
ssh-keygen -A
copy_openssh_keys || generate_keys
PYTHONPATH=. python3 tests/e2e/fixtures/pin_hostkeys.py mkinitcpio MkinitcpioBackend
ssh-keygen -A
copy_openssh_keys || generate_keys
dropbear -F -E -p "127.0.0.1:$port" \
    -r /etc/dropbear/dropbear_ecdsa_host_key \
    -r /etc/dropbear/dropbear_rsa_host_key 2>/dev/null &
sleep 2
ssh-keyscan -p "$port" 127.0.0.1 2>/dev/null | grep -v '^#' | sed 's/^[^ ]* /SERVED /'
