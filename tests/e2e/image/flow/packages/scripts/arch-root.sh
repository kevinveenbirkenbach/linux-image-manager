#!/bin/bash
# Param: $1 folder of the new root

set -euo pipefail

mirror=https://geo.mirror.pkgbuild.com

inside() {
  unshare --mount bash "${BASH_SOURCE[0]%/*}/in-root.sh" "$@"
}

mkdir "$1"
for suffix in "" .sig; do
  curl --fail --silent --show-error --retry 3 --retry-all-errors --output "$1.tar.zst$suffix" \
    "$mirror/iso/latest/archlinux-bootstrap-x86_64.tar.zst$suffix"
done
gpg --dearmor --output "$1.gpg" /usr/share/keyrings/archlinux.gpg
gpgv --keyring "$1.gpg" "$1.tar.zst.sig" "$1.tar.zst"
tar --zstd --numeric-owner --strip-components=1 -C "$1" -xf "$1.tar.zst" root.x86_64
cp --remove-destination /etc/resolv.conf "$1/etc/resolv.conf"
sed -i "s|^#\(Server = $mirror/\)|\1|" "$1/etc/pacman.d/mirrorlist"
grep --quiet "^Server = " "$1/etc/pacman.d/mirrorlist"
inside "$1" pacman-key --init
inside "$1" pacman-key --populate archlinux
inside "$1" pacman -Syu --noconfirm python mkinitcpio linux
