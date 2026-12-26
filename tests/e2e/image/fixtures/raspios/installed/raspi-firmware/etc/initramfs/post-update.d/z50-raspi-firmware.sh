#!/bin/sh
set -e
version=$1 initramfs=$2
flavour=${version#*-rpi-}
case "$flavour" in
  2712) name=initramfs_2712 ;;
  v[678]) name=initramfs$(echo "${flavour#v}" | sed 's/^6//') ;;
  *)
    echo "WARNING: Unsupported initramfs version ($version) - skipping setup" >&2
    exit 0
    ;;
esac
newest=$(find /boot -maxdepth 1 -name "initrd.img-*-rpi-$flavour" | sort -r | head -n 1)
[ "$initramfs" = "$newest" ] || exit 0
mkdir -p /boot/firmware
cp "$initramfs" "/boot/firmware/$name"
