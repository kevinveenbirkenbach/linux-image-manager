#!/bin/bash

set -euo pipefail

: "${WORK_DIR:?set WORK_DIR}"
: "${REPO_ROOT:?set REPO_ROOT}"
: "${PASSPHRASE:?set PASSPHRASE}"
: "${SSH_PUBKEY:?set SSH_PUBKEY}"
SUITE="${DEBIAN_SUITE:-stable}"  # nocheck: clean.default-value -- optional manual override; the harness never sets it
MIRROR="${DEBIAN_MIRROR:-http://deb.debian.org/debian}"  # nocheck: clean.default-value -- optional manual override; the harness never sets it
DEBIAN_KEYRING=/usr/share/keyrings/debian-archive-keyring.gpg
MAPPER_NAME="cryptroot"
DEBIAN_CHROOT_PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin

ROOTFS="$WORK_DIR/rootfs"
IMAGE="$WORK_DIR/image.raw"
HOOK_SRC="$REPO_ROOT/lim/configuration/initramfs-tools"
LOOP=""

# shellcheck source=tests/e2e/qemu/scripts/steps.sh
source "$(dirname "${BASH_SOURCE[0]}")/steps.sh"

in_chroot() {
  chroot "$ROOTFS" /usr/bin/env PATH="$DEBIAN_CHROOT_PATH" "$@"
}

cleanup() {
  set +e
  for m in dev/pts dev proc sys; do
    mountpoint -q "$ROOTFS/$m" && umount -l "$ROOTFS/$m"
  done
  release_image_devices "$WORK_DIR/mnt" "$MAPPER_NAME" "$LOOP"
}
trap cleanup EXIT

banner "bootstrapping Debian rootfs with debootstrap ($SUITE)"
mkdir -p "$ROOTFS"
debootstrap --arch=amd64 --variant=minbase \
  --keyring="$DEBIAN_KEYRING" --force-check-gpg \
  --include=linux-image-amd64,cryptsetup,cryptsetup-initramfs,dropbear-initramfs,tor,busybox,systemd-sysv,udev,ifupdown,isc-dhcp-client \
  "$SUITE" "$ROOTFS" "$MIRROR"

banner "binding chroot filesystems"
cp /etc/resolv.conf "$ROOTFS/etc/resolv.conf"
for m in proc sys dev dev/pts; do
  mkdir -p "$ROOTFS/$m"
  mount --bind "/$m" "$ROOTFS/$m"
done

banner "creating the LUKS image (UUID must exist before update-initramfs)"
truncate -s 6G "$IMAGE"
LOOP="$(losetup -f --show "$IMAGE")"
luks_format_image "$LOOP" "$PASSPHRASE"
LUKS_UUID="$(cryptsetup luksUUID "$LOOP")"

banner "configuring crypttab / fstab / networking"
echo "$MAPPER_NAME UUID=$LUKS_UUID none luks,initramfs" > "$ROOTFS/etc/crypttab"
echo "/dev/mapper/$MAPPER_NAME / ext4 defaults,noatime 0 1" > "$ROOTFS/etc/fstab"
echo "lim-e2e" > "$ROOTFS/etc/hostname"
sed -i 's/^MODULES=.*/MODULES=most/' "$ROOTFS/etc/initramfs-tools/initramfs.conf"

banner "authorizing the ssh key for dropbear-initramfs"
install -D -m0600 "$SSH_PUBKEY" "$ROOTFS/etc/dropbear/initramfs/authorized_keys"

banner "installing the real lim initramfs-tools tor hooks"
install -D -m0755 "$HOOK_SRC/hook"     "$ROOTFS/etc/initramfs-tools/hooks/tor"
install -D -m0755 "$HOOK_SRC/premount" "$ROOTFS/etc/initramfs-tools/scripts/init-premount/tor"
install -D -m0755 "$HOOK_SRC/bottom"   "$ROOTFS/etc/initramfs-tools/scripts/init-bottom/tor"
install -D -m0644 "$HOOK_SRC/torrc"        "$ROOTFS/etc/tor/initramfs-torrc"
append_test_network_conf "$ROOTFS/etc/tor/initramfs-torrc" "${TOR_TEST_NETWORK_CONF:-}"

generate_onion_keys "$ROOTFS/etc/tor/initramfs-onion" "$WORK_DIR"
ONION_ADDRESS="$(cat "$ROOTFS/etc/tor/initramfs-onion/hostname")"

banner "baking the boot-ok marker service + serial getty"
write_boot_ok_service "$ROOTFS" LIM_UNLOCK_BOOT_OK
in_chroot systemctl enable lim-boot-ok.service serial-getty@ttyS0.service

banner "generating the initramfs (update-initramfs)"
if ! in_chroot update-initramfs -c -k all; then
  in_chroot update-initramfs -u -k all
fi

banner "exporting kernel + initramfs"
KERNEL_IMG="$(find "$ROOTFS/boot" -maxdepth 1 -name 'vmlinuz-*' | sort | tail -1)"
INITRAMFS_IMG="$(find "$ROOTFS/boot" -maxdepth 1 -name 'initrd.img-*' | sort | tail -1)"
export_boot_files "$KERNEL_IMG" "$INITRAMFS_IMG" "$ROOTFS/boot" "$WORK_DIR"

banner "unbinding chroot filesystems"
for m in dev/pts dev proc sys; do umount -l "$ROOTFS/$m"; done

open_luks_volume "$LOOP" "$MAPPER_NAME" "$PASSPHRASE"
copy_rootfs_into_volume "$ROOTFS" "$WORK_DIR/mnt" "$MAPPER_NAME"
close_image_volume "$WORK_DIR/mnt" "$MAPPER_NAME" "$LOOP"
LOOP=""

write_image_env "$WORK_DIR" "$LUKS_UUID" "$MAPPER_NAME" "$ONION_ADDRESS" "$IMAGE"
