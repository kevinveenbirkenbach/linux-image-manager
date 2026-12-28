#!/bin/bash

set -euo pipefail

MODE="${1:?set the mode: prepare or tamper}"
IMAGE="${2:?set the image path}"
MAPPER=lim-e2e-tang
BOOT_FSTAB_LINE="/dev/vda1 /boot/firmware vfat defaults,nofail 0 2"
MNT="$(mktemp -d)"
LOOP="$(losetup --find --show --partscan "$IMAGE")"

cleanup() {
  set +e
  mountpoint -q "$MNT" && umount "$MNT"
  [ -e "/dev/mapper/$MAPPER" ] && cryptsetup close "$MAPPER"
  losetup -d "$LOOP"
  rmdir "$MNT"
}
trap cleanup EXIT
udevadm settle

write_boot_files() {
  mount "${LOOP}p1" "$MNT"
  printf 'auto_initramfs=1\n' > "$MNT/config.txt"
  printf 'console=serial0,115200 root=/dev/mapper/cryptroot rootwait\n' > "$MNT/cmdline.txt"
  umount "$MNT"
}

prepare_root() {
  local watcher="$1"
  cryptsetup open --key-file - "${LOOP}p2" "$MAPPER"
  mount "/dev/mapper/$MAPPER" "$MNT"
  printf '%s\n' "$BOOT_FSTAB_LINE" >> "$MNT/etc/fstab"
  install -D -m0755 "$watcher" "$MNT/usr/lib/lim/watcher-send"
  umount "$MNT"
  cryptsetup close "$MAPPER"
}

tamper_boot_file() {
  local name="$1"
  mount "${LOOP}p1" "$MNT"
  printf 'init=/bin/sh\n' >> "$MNT/$name"
  umount "$MNT"
}

case "$MODE" in
  prepare)
    write_boot_files
    prepare_root "${3:?set the fake watcher-send script}"
    ;;
  tamper)
    tamper_boot_file "${3:?set the boot file name}"
    ;;
  *)
    echo "Unknown mode $MODE: use prepare or tamper" >&2
    exit 2
    ;;
esac
