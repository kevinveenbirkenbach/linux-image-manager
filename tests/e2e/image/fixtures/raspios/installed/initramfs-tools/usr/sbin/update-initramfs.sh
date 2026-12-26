#!/bin/sh
set -e
update_initramfs=$(sed -n "s/^update_initramfs=//p" /etc/initramfs-tools/update-initramfs.conf)

refuse() {
  echo "$1" >&2
  exit 2
}

kernels() {
  find /boot -maxdepth 1 -name 'vmlinuz-*' | sed 's|/boot/vmlinuz-||' | sort
}

with_initramfs() {
  kernels | sort -r | while read -r kernel; do
    [ ! -e "/boot/initrd.img-$kernel" ] || echo "$kernel"
  done
}

build() {
  initramfs=/boot/initrd.img-$1
  if [ "$mode$update_initramfs" = -uno ]; then
    echo "update-initramfs: Not updating initramfs."
    return
  fi
  echo "update-initramfs: Generating $initramfs"
  mkinitramfs -o "$initramfs.new" "$1" || {
    code=$?
    rm -f "$initramfs.new"
    echo "update-initramfs: failed for $initramfs with $code." >&2
    exit "$code"
  }
  mv -f "$initramfs.new" "$initramfs"
  run-parts --arg="$1" --arg="$initramfs" /etc/initramfs/post-update.d
  echo "$1" >> /var/log/stand-in-initramfs.log
}

if [ -n "$DPKG_MAINTSCRIPT_PACKAGE" ] && [ "$*" = -u ]; then
  touch /var/lib/dpkg/triggers/update-initramfs
  echo "update-initramfs: deferring update (trigger activated)"
  exit 0
fi

mode='' version=''
while [ $# -gt 0 ]; do
  case "$1" in
    -c | -u) mode=$1 ;;
    -k) version=$2; shift ;;
    *) refuse "Extra argument '$1'" ;;
  esac
  shift
done
[ -n "$mode" ] || refuse "You must specify at least one of -c, -u, or -d."
case "$mode$version" in
  -c) refuse "Create mode requires a version argument" ;;
  -call) versions=$(kernels) ;;
  -uall) versions=$(with_initramfs) ;;
  -u) versions=$(with_initramfs | head -n 1) ;;
  *) versions=$version ;;
esac
[ -z "$versions" ] || sleep 2
for kernel in $versions; do
  build "$kernel"
done
