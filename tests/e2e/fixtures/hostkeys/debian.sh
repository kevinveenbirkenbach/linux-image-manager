#!/bin/bash
set -e
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq >/dev/null
apt-get install -y -qq dropbear-initramfs openssh-client python3 python3-yaml >/dev/null
PYTHONPATH=. python3 tests/e2e/fixtures/pin_hostkeys.py initramfs_tools InitramfsToolsBackend
dropbear -F -E -p 127.0.0.1:2222 \
    -r /etc/dropbear/initramfs/dropbear_ed25519_host_key \
    -r /etc/dropbear/initramfs/dropbear_ecdsa_host_key \
    -r /etc/dropbear/initramfs/dropbear_rsa_host_key 2>/dev/null &
sleep 2
ssh-keyscan -p 2222 127.0.0.1 2>/dev/null | grep -v '^#' | sed 's/^[^ ]* /SERVED /'
