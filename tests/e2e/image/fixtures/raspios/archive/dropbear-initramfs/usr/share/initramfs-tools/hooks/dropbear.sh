#!/bin/sh
[ "$1" != prereqs ] || exit 0
source=/etc/dropbear/initramfs

cp -p /usr/sbin/dropbear "$DESTDIR/usr/sbin/" || exit 1
home=$(mktemp -d "$DESTDIR/root-XXXXXXXXXX")
printf 'root:*:0:0::/%s:/bin/sh\n' "${home##*/}" >> "$DESTDIR/etc/passwd"
mkdir -p "$DESTDIR/etc/dropbear" "$home/.ssh"
cp -p "$source"/dropbear.conf "$source"/dropbear_*_host_key "$DESTDIR/etc/dropbear/" ||
  echo "dropbear: WARNING: Missing host keys, SSH login to initramfs won't work!" >&2
cat "$source/authorized_keys" > "$home/.ssh/authorized_keys"
grep -qE '^(ssh-(rsa|ed25519)|ecdsa-sha2-nistp256) ' "$home/.ssh/authorized_keys" ||
  echo "dropbear: WARNING: Invalid authorized_keys file, SSH login to initramfs won't work!" >&2
exit 0
