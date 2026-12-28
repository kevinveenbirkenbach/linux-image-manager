#!/bin/sh
set -e
echo "mkinitcpio $*" >> /var/log/lim-e2e-tools.log
busybox sleep 2
stage=$(mktemp -d)
mkdir -p "$stage/hooks" "$stage/usr/bin"

put() {
  mkdir -p "$stage/$(busybox dirname "$2")"
  cat "$1" > "$stage/$2"
}

hooks=$(sed -n 's/^HOOKS=(\(.*\))$/\1/p' /etc/mkinitcpio.conf)
for hook in $hooks; do
  echo "$hook" > "$stage/hooks/$hook"
  case "$hook" in
    encryptssh) echo stand-in > "$stage/usr/bin/cryptsetup" ;;
    tor)
      put /usr/bin/tor usr/bin/tor
      put /etc/tor/initramfs-onion/hostname etc/tor/onion/hostname
      put /etc/tor/initramfs-onion/hs_ed25519_secret_key etc/tor/onion/hs_ed25519_secret_key
      ;;
    dropbear)
      echo stand-in > "$stage/usr/bin/dropbear"
      put /etc/dropbear/root_key root/.ssh/authorized_keys
      mkdir -p "$stage/etc/dropbear"
      for kind in ecdsa rsa; do
        busybox cut -d ' ' -f 2 "/etc/ssh/ssh_host_${kind}_key.pub" | busybox base64 -d |
          cat - "/etc/ssh/ssh_host_${kind}_key" > "$stage/etc/dropbear/dropbear_${kind}_host_key"
      done
      ;;
  esac
done
for kernel in /usr/lib/modules/*; do
  put "$kernel/modules.builtin" "$kernel/modules.builtin"
done
cd "$stage"
busybox find ./* | sed 's|^\./||' | busybox cpio -o -H newc > /boot/initramfs-linux.img
rm -r "$stage"
