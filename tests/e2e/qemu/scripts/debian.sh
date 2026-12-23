#!/bin/bash

set -euo pipefail

: "${WORK_DIR:?set WORK_DIR}"
: "${REPO_ROOT:?set REPO_ROOT}"
: "${PASSPHRASE:?set PASSPHRASE}"
: "${SSH_PUBKEY:?set SSH_PUBKEY}"
: "${ARCH:?set ARCH to x86_64 or aarch64}"
: "${PARTITIONED:?set PARTITIONED to 1 for a boot partition before the LUKS root, else 0}"
: "${STALE_TORRC:?set STALE_TORRC to 1 to bake an empty initramfs torrc, else 0}"
: "${SYSTEM_SSH_USER?set SYSTEM_SSH_USER to a login for a running-system SSH onion, or empty}"
SUITE="${DEBIAN_SUITE:-stable}"  # nocheck: clean.default-value -- optional manual override; the harness never sets it
MIRROR="${DEBIAN_MIRROR:-http://deb.debian.org/debian}"  # nocheck: clean.default-value -- optional manual override; the harness never sets it
DEBIAN_KEYRING=/usr/share/keyrings/debian-archive-keyring.gpg
MAPPER_NAME="cryptroot"
DEBIAN_CHROOT_PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin

ROOTFS="$WORK_DIR/rootfs"
IMAGE="$WORK_DIR/image.raw"
HOOK_SRC="$REPO_ROOT/lim/configuration/initramfs-tools"
BOOT_PARTITION_TABLE="$(dirname "${BASH_SOURCE[0]}")/boot-partition.sfdisk"
LOOP=""
LUKS_DEV=""

# shellcheck source=tests/e2e/qemu/scripts/steps.sh
source "$(dirname "${BASH_SOURCE[0]}")/steps.sh"
# shellcheck source=tests/e2e/qemu/scripts/system-ssh.sh
source "$(dirname "${BASH_SOURCE[0]}")/system-ssh.sh"

case "$ARCH" in
  x86_64)  DEB_ARCH=amd64; CONSOLE=ttyS0 ;;
  aarch64) DEB_ARCH=arm64; CONSOLE=ttyAMA0 ;;
  *) echo "Unsupported ARCH: $ARCH" >&2; exit 2 ;;
esac
QEMU_USER_IN_ROOTFS="$ROOTFS/usr/bin/qemu-$ARCH-static"
PACKAGES="linux-image-$DEB_ARCH,cryptsetup,cryptsetup-initramfs,dropbear-initramfs,tor,busybox,systemd-sysv,udev,ifupdown,isc-dhcp-client"
if [ -n "$SYSTEM_SSH_USER" ]; then
  PACKAGES="$PACKAGES,$(system_ssh_packages)"
fi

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

require_foreign_emulation() {
  local qemu_user
  if ! qemu_user="$(command -v "qemu-$ARCH-static")"; then
    echo "qemu-$ARCH-static is missing: install qemu-user-static to build a $DEB_ARCH rootfs" >&2
    exit 1
  fi
  if [ ! -e "/proc/sys/fs/binfmt_misc/qemu-$ARCH" ]; then
    echo "No binfmt_misc entry qemu-$ARCH: register it (qemu-user-static, binfmt-support)" >&2
    exit 1
  fi
  install -D -m0755 "$qemu_user" "$QEMU_USER_IN_ROOTFS"
}

banner "bootstrapping Debian $DEB_ARCH rootfs with debootstrap ($SUITE)"
mkdir -p "$ROOTFS"
if [ "$ARCH" = "$(uname -m)" ]; then
  debootstrap --arch="$DEB_ARCH" --variant=minbase \
    --keyring="$DEBIAN_KEYRING" --force-check-gpg \
    --include="$PACKAGES" "$SUITE" "$ROOTFS" "$MIRROR"
else
  debootstrap --foreign --arch="$DEB_ARCH" --variant=minbase \
    --keyring="$DEBIAN_KEYRING" --force-check-gpg \
    --include="$PACKAGES" "$SUITE" "$ROOTFS" "$MIRROR"
  require_foreign_emulation
  banner "running the debootstrap second stage under qemu-$ARCH-static"
  chroot "$ROOTFS" /debootstrap/debootstrap --second-stage
fi

banner "binding chroot filesystems"
cp /etc/resolv.conf "$ROOTFS/etc/resolv.conf"
for m in proc sys dev dev/pts; do
  mkdir -p "$ROOTFS/$m"
  mount --bind "/$m" "$ROOTFS/$m"
done

banner "creating the LUKS image (UUID must exist before update-initramfs)"
truncate -s 6G "$IMAGE"
if [ "$PARTITIONED" = 1 ]; then
  sfdisk -q "$IMAGE" < "$BOOT_PARTITION_TABLE"
  LOOP="$(losetup -f --show --partscan "$IMAGE")"
  mkfs.vfat "${LOOP}p1"
  LUKS_DEV="${LOOP}p2"
  install -d "$ROOTFS/boot/firmware"
  install -D -m0755 "$(dirname "${BASH_SOURCE[0]}")/copy-initramfs.sh" \
    "$ROOTFS/etc/initramfs/post-update.d/copy-initramfs"
else
  LOOP="$(losetup -f --show "$IMAGE")"
  LUKS_DEV="$LOOP"
fi
luks_format_image "$LUKS_DEV" "$PASSPHRASE"
LUKS_UUID="$(cryptsetup luksUUID "$LUKS_DEV")"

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
if [ "$STALE_TORRC" = 1 ]; then
  banner "emptying the initramfs torrc so only a boot-update can bring the onion up"
  : > "$ROOTFS/etc/tor/initramfs-torrc"
fi

generate_onion_keys "$ROOTFS/etc/tor/initramfs-onion" "$WORK_DIR"
ONION_ADDRESS="$(cat "$ROOTFS/etc/tor/initramfs-onion/hostname")"

if [ -n "$SYSTEM_SSH_USER" ]; then
  install_system_login "$ROOTFS" "$SYSTEM_SSH_USER" "$SSH_PUBKEY"
  install_system_onion "$ROOTFS" "$WORK_DIR" "${TOR_TEST_NETWORK_CONF:-}"
fi

banner "baking the boot-ok marker service + serial getty"
write_boot_ok_service "$ROOTFS" LIM_UNLOCK_BOOT_OK
in_chroot systemctl enable lim-boot-ok.service "serial-getty@$CONSOLE.service"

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
rm -f "$QEMU_USER_IN_ROOTFS"

open_luks_volume "$LUKS_DEV" "$MAPPER_NAME" "$PASSPHRASE"
copy_rootfs_into_volume "$ROOTFS" "$WORK_DIR/mnt" "$MAPPER_NAME"
close_image_volume "$WORK_DIR/mnt" "$MAPPER_NAME" "$LOOP"
LOOP=""

write_image_env "$WORK_DIR" "$LUKS_UUID" "$MAPPER_NAME" "$ONION_ADDRESS" "$IMAGE"
if [ -n "$SYSTEM_SSH_USER" ]; then
  record_system_onion "$ROOTFS" "$WORK_DIR/image.env"
fi
