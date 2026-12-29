#!/bin/bash

set -euo pipefail

: "${WORK_DIR:?set WORK_DIR}"
: "${REPO_ROOT:?set REPO_ROOT}"
: "${SSH_PUBKEY:?set SSH_PUBKEY}"
SUITE=stable
MIRROR=http://deb.debian.org/debian
DEBIAN_KEYRING=/usr/share/keyrings/debian-archive-keyring.gpg
BOOT_PACKAGES="linux-image-amd64,initramfs-tools,systemd-sysv,udev,openssh-server"
LIM_PACKAGES="python3,python3-yaml,sudo,cryptsetup,systemd-cryptsetup,btrfs-progs,fdisk"

ROOTFS="$WORK_DIR/rootfs"
IMAGE="$WORK_DIR/image.raw"

# shellcheck source=tests/e2e/qemu/scripts/steps.sh
source "$(dirname "${BASH_SOURCE[0]}")/steps.sh"
# shellcheck source=tests/e2e/qemu/scripts/system-ssh.sh
source "$(dirname "${BASH_SOURCE[0]}")/system-ssh.sh"

banner "bootstrapping a Debian machine without encryption ($SUITE)"
debootstrap --arch=amd64 --variant=minbase \
  --keyring="$DEBIAN_KEYRING" --force-check-gpg \
  --include="$BOOT_PACKAGES,$LIM_PACKAGES" "$SUITE" "$ROOTFS" "$MIRROR"

banner "configuring login, network and lim"
echo "lim-e2e" > "$ROOTFS/etc/hostname"
echo "/dev/vda / ext4 defaults,noatime 0 1" > "$ROOTFS/etc/fstab"
printf '[Match]\nName=eth0\n[Network]\nDHCP=yes\n' > "$ROOTFS/etc/systemd/network/eth0.network"
system_chroot "$ROOTFS" systemctl enable systemd-networkd.service ssh.service
install -D -m0600 "$SSH_PUBKEY" "$ROOTFS/root/.ssh/authorized_keys"
install -d "$ROOTFS/opt/lim"
cp -r "$REPO_ROOT/lim" "$REPO_ROOT/main.py" "$ROOTFS/opt/lim/"

export_boot_files \
  "$(find "$ROOTFS/boot" -maxdepth 1 -name 'vmlinuz-*' | sort | tail -1)" \
  "$(find "$ROOTFS/boot" -maxdepth 1 -name 'initrd.img-*' | sort | tail -1)" \
  "$ROOTFS/boot" "$WORK_DIR"

banner "writing the root disk"
truncate -s 4G "$IMAGE"
mkfs.ext4 -q -d "$ROOTFS" "$IMAGE"
write_image_env "$WORK_DIR" "" "" "" "$IMAGE"
