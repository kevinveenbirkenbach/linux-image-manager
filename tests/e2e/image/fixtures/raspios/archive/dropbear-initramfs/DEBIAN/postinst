#!/bin/sh
set -e
folder=/etc/dropbear/initramfs
if [ -z "$(find "$folder" -name 'dropbear_*_host_key')" ]; then
  for kind in rsa ecdsa ed25519; do
    dropbearkey -t "$kind" -f "$folder/dropbear_${kind}_host_key"
  done
fi
update-initramfs -u
