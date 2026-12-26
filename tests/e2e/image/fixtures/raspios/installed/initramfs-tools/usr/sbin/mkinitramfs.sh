#!/bin/sh
umask 0022
CONFDIR=/etc/initramfs-tools
if [ "$1" != -o ] || [ $# -ne 3 ]; then
  echo "Usage: mkinitramfs [option]... -o outfile [version]" >&2
  exit 2
fi
outfile=$2 version=$3
MODULESDIR=/lib/modules/$version

setting() {
  sed -n "s/^$1=//p" "$CONFDIR/initramfs.conf" | tail -n 1
}

mask=$(setting UMASK)
[ -z "$mask" ] || umask "$mask"
compress=$(setting COMPRESS)
command -v "$compress" > /dev/null || echo "W: No $compress in $PATH, using gzip" >&2
[ -e "$MODULESDIR" ] || echo "W: missing $MODULESDIR" >&2

if [ "$(setting MODULES)" = dep ]; then
  if [ ! -d /sys/devices ]; then
    echo "mkinitramfs: MODULES dep requires mounted sysfs on /sys" >&2
    exit 1
  fi
  device=$(awk '$2 == "/" { print $1 }' /proc/mounts | tail -n 1)
  if [ ! -b "$device" ]; then
    echo "mkinitramfs: failed to determine device for /" >&2
    exit 1
  fi
fi

touch "$outfile"
DESTDIR=$(mktemp -d /var/tmp/mkinitramfs_XXXXXX) || exit 1
trap 'rm -rf "$DESTDIR"' EXIT
chmod 755 "$DESTDIR"
export CONFDIR DESTDIR MODULESDIR version
for folder in bin lib sbin; do
  mkdir -p "$DESTDIR/usr/$folder"
  ln -s "usr/$folder" "$DESTDIR/$folder"
done
mkdir -p "$DESTDIR/etc" "$DESTDIR/run" "$DESTDIR/scripts" "$DESTDIR$MODULESDIR"
for scripts in /usr/share/initramfs-tools/scripts "$CONFDIR/scripts"; do
  [ ! -d "$scripts" ] || cp -a "$scripts/." "$DESTDIR/scripts/"
done

for hook in /usr/share/initramfs-tools/hooks/* "$CONFDIR"/hooks/*; do
  if [ ! -f "$hook" ] || [ ! -x "$hook" ]; then
    continue
  fi
  "$hook" prereqs > /dev/null || exit 1
  "$hook" || {
    code=$?
    echo "E: $hook failed with return $code." >&2
    exit "$code"
  }
done

cd "$DESTDIR" || exit 1
find . | sort | cpio -o -H newc 2> /dev/null | gzip > "$outfile"
