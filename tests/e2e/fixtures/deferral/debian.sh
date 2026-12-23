#!/bin/bash
set -e
export DEBIAN_FRONTEND=noninteractive
KERNEL=0.0.0-lim
apt-get update -qq >/dev/null
apt-get install -y -qq initramfs-tools python3 python3-yaml >/dev/null
mkdir -p "/lib/modules/$KERNEL"
printf 'CONFIG_RD_ZSTD=y\nCONFIG_RD_GZIP=y\n' >"/boot/config-$KERNEL"
touch "/boot/vmlinuz-$KERNEL"
depmod "$KERNEL"
update-initramfs -c -k "$KERNEL" >/dev/null 2>&1
PYTHONPATH=. python3 tests/e2e/fixtures/install_deferred.py "$1"
