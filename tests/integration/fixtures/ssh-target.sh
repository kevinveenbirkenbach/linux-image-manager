#!/bin/bash
set -euo pipefail

: "${1:?pass the SSH login to create}"
: "${2:?pass the fake initramfs image path}"
login="$1"
initrd="$2"
fixtures="$(dirname "${BASH_SOURCE[0]}")"
state=/srv/lim-it

export DEBIAN_FRONTEND=noninteractive
apt-get update -qq >/dev/null
apt-get install -y -qq --no-install-recommends openssh-server sudo python3 python3-yaml >/dev/null

useradd --create-home --shell /bin/bash "$login"
usermod -p '*' "$login"
install -d -m 0700 -o "$login" -g "$login" "/home/$login/.ssh"
install -m 0600 -o "$login" -g "$login" "$state/client_key.pub" "/home/$login/.ssh/authorized_keys"
printf '%s ALL=(ALL) NOPASSWD: ALL\n' "$login" > /etc/sudoers.d/lim-it
chmod 0440 /etc/sudoers.d/lim-it

rm -f /etc/ssh/ssh_host_*
install -m 0600 "$state/host_key" /etc/ssh/ssh_host_ed25519_key
install -m 0644 "$state/host_key.pub" /etc/ssh/ssh_host_ed25519_key.pub

install -d -m 0755 /etc/initramfs-tools /boot
install -d -m 0700 /etc/dropbear/initramfs
install -m 0600 "$state/old_key.pub" /etc/dropbear/initramfs/authorized_keys
install -m 0755 "$fixtures/update-initramfs.sh" /usr/local/sbin/update-initramfs
install -m 0755 "$fixtures/lsinitramfs.sh" /usr/local/sbin/lsinitramfs
install -m 0644 "$state/listing" "$initrd"
printf '%s\n' "$initrd" > /etc/lim-it-initrd

install -d -m 0755 /run/sshd
echo LIM_IT_READY
exec /usr/sbin/sshd -D -e -o UsePAM=no -o PasswordAuthentication=no \
  -o HostKey=/etc/ssh/ssh_host_ed25519_key
