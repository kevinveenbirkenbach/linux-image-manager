#!/bin/sh
if [ $# -eq 0 ]; then
  echo "Usage: lsinitramfs [-l] initramfs-file..." >&2
  exit 2
fi
for initramfs in "$@"; do
  if [ ! -f "$initramfs" ]; then
    echo "unmkinitramfs: $initramfs: No such file or directory" >&2
    exit 1
  fi
  gzip -t "$initramfs" || exit 1
  gzip -dc "$initramfs" | cpio -t 2> /dev/null | sed 's|^\./||'
done
