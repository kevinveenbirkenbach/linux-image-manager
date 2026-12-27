#!/bin/sh
if [ $# -eq 0 ]; then
  echo "Usage: lsinitramfs [-l] initramfs-file..." >&2
  exit 2
fi
list=-t
if [ "$1" = -l ]; then
  list=-tv
  shift
fi
for initramfs in "$@"; do
  if [ ! -f "$initramfs" ]; then
    echo "unmkinitramfs: $initramfs: No such file or directory" >&2
    exit 1
  fi
  gzip -t "$initramfs" || exit 1
  gzip -dc "$initramfs" | cpio "$list" 2> /dev/null |
    sed -E -e 's#^([^ ]{10}) 0/0 #\1 1 root root #' \
      -e 's#^([^ ]{10}) ([^ /]+)/([^ ]+) #\1 1 \2 \3 #' -e 's#(^| )\./#\1#'
done
