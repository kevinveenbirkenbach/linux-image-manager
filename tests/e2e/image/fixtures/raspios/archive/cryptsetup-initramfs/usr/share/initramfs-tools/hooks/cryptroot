#!/bin/sh
[ "$1" != prereqs ] || exit 0
mounted=$(awk '$2 == "/" { print $1 }' /proc/mounts | tail -n 1)
mkdir "$DESTDIR/cryptroot"
grep -sv '^#' /etc/crypttab | while read -r name source key options; do
  case ",$options," in
    *,initramfs,*) ;;
    *) [ "/dev/mapper/$name" = "$mounted" ] || continue ;;
  esac
  echo "$name $source $key $options"
done > "$DESTDIR/cryptroot/crypttab"
[ -s "$DESTDIR/cryptroot/crypttab" ] ||
  echo "cryptsetup: WARNING: Couldn't determine root device" >&2
find "$MODULESDIR/" -name 'dm-crypt.ko*' | while read -r module; do
  mkdir -p "$DESTDIR/usr${module%/*}"
  cp -p "$module" "$DESTDIR/usr$module"
done
cp -p /usr/sbin/cryptsetup "$DESTDIR/usr/sbin/" &&
  cp -p /usr/share/cryptsetup/initramfs/bin/cryptroot-unlock "$DESTDIR/usr/bin/cryptroot-unlock"
