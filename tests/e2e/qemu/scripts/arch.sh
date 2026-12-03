#!/bin/bash

set -euo pipefail

: "${WORK_DIR:?set WORK_DIR}"
: "${REPO_ROOT:?set REPO_ROOT}"
: "${PASSPHRASE:?set PASSPHRASE}"
: "${SSH_PUBKEY:?set SSH_PUBKEY}"
: "${ARCH:?set ARCH to x86_64 or aarch64}"
MAPPER_NAME="cryptroot"

ROOTFS="$WORK_DIR/rootfs"
IMAGE="$WORK_DIR/image.raw"
INITCPIO_SRC="$REPO_ROOT/lim/configuration/initcpio"
LOOP=""

# shellcheck source=tests/e2e/qemu/scripts/steps.sh
source "$(dirname "${BASH_SOURCE[0]}")/steps.sh"

case "$ARCH" in
  x86_64)  KERNEL_PKG=linux; CONSOLE=ttyS0 ;;
  aarch64) KERNEL_PKG=linux; CONSOLE=ttyAMA0 ;;
  *) echo "Unsupported ARCH: $ARCH" >&2; exit 2 ;;
esac

cleanup() {
  set +e
  release_image_devices "$WORK_DIR/mnt" "$MAPPER_NAME" "$LOOP"
}
trap cleanup EXIT

banner "bootstrapping rootfs with pacstrap"
mkdir -p "$ROOTFS"
printf '\n%.0s' $(seq 100) > "$WORK_DIR/pacman-default-answers"
pacstrap -c "$ROOTFS" \
  base "$KERNEL_PKG" mkinitcpio cryptsetup \
  busybox tor openssh \
  mkinitcpio-utils mkinitcpio-netconf mkinitcpio-dropbear \
  < "$WORK_DIR/pacman-default-answers"

banner "configuring mkinitcpio (virtio modules, tor between netconf/dropbear)"
cat > "$ROOTFS/etc/mkinitcpio.conf" <<EOF
MODULES=(virtio_pci virtio_blk virtio_net)
BINARIES=(/usr/lib/libgcc_s.so.1)
FILES=()
HOOKS=(base udev modconf keyboard block ptsmount netconf tor dropbear encryptssh filesystems fsck)
EOF

banner "adding a devpts-mount hook (dropbear needs a PTY for encryptssh)"
cat > "$ROOTFS/etc/initcpio/install/ptsmount" <<'EOF'
#!/bin/bash
build() { add_runscript; }
help() { echo "Mount devpts so dropbear can allocate PTYs for encryptssh."; }
EOF
cat > "$ROOTFS/etc/initcpio/hooks/ptsmount" <<'EOF'
#!/usr/bin/ash
run_hook() {
    mkdir -p /dev/pts
    mount -t devpts devpts /dev/pts -o mode=620,gid=5,ptmxmode=666 2>/dev/null
    [ -e /dev/ptmx ] || ln -s /dev/pts/ptmx /dev/ptmx
}
EOF

banner "installing the real lim initcpio files"
install -D -m0644 "$INITCPIO_SRC/install" "$ROOTFS/etc/initcpio/install/tor"
install -D -m0644 "$INITCPIO_SRC/hook"    "$ROOTFS/etc/initcpio/hooks/tor"
install -D -m0644 "$INITCPIO_SRC/torrc"       "$ROOTFS/etc/tor/initramfs-torrc"
append_test_network_conf "$ROOTFS/etc/tor/initramfs-torrc" "${TOR_TEST_NETWORK_CONF:-}"

generate_onion_keys "$ROOTFS/etc/tor/initramfs-onion" "$WORK_DIR"
ONION_ADDRESS="$(cat "$ROOTFS/etc/tor/initramfs-onion/hostname")"

banner "authorizing the ssh key for dropbear"
install -D -m0600 "$SSH_PUBKEY" "$ROOTFS/etc/dropbear/root_key"

banner "baking the boot-ok marker service"
write_boot_ok_service "$ROOTFS" LIM_UNLOCK_BOOT_OK
ln -sf /etc/systemd/system/lim-boot-ok.service \
  "$ROOTFS/etc/systemd/system/multi-user.target.wants/lim-boot-ok.service"
ln -sf "/usr/lib/systemd/system/getty@.service" \
  "$ROOTFS/etc/systemd/system/getty.target.wants/getty@$CONSOLE.service"

banner "generating the initramfs"
arch-chroot "$ROOTFS" ssh-keygen -A
arch-chroot "$ROOTFS" mkinitcpio -P

banner "creating the LUKS image"
truncate -s 4G "$IMAGE"
LOOP="$(losetup -f --show "$IMAGE")"
luks_format_image "$LOOP" "$PASSPHRASE"
LUKS_UUID="$(cryptsetup luksUUID "$LOOP")"
open_luks_volume "$LOOP" "$MAPPER_NAME" "$PASSPHRASE"

copy_rootfs_into_volume "$ROOTFS" "$WORK_DIR/mnt" "$MAPPER_NAME"
echo "/dev/mapper/$MAPPER_NAME / ext4 defaults,noatime 0 1" > "$WORK_DIR/mnt/etc/fstab"
KERNEL_IMG="$(find "$ROOTFS/boot" -maxdepth 1 -name 'vmlinuz-*' | sort | head -1)"
INITRAMFS_IMG="$(find "$ROOTFS/boot" -maxdepth 1 -name 'initramfs-*.img' \
  ! -name '*fallback*' | sort | head -1)"
export_boot_files "$KERNEL_IMG" "$INITRAMFS_IMG" "$ROOTFS/boot" "$WORK_DIR"
close_image_volume "$WORK_DIR/mnt" "$MAPPER_NAME" "$LOOP"
LOOP=""

write_image_env "$WORK_DIR" "$LUKS_UUID" "$MAPPER_NAME" "$ONION_ADDRESS" "$IMAGE"
