#!/bin/bash

SYSTEM_ONION_DIR="var/lib/tor/lim-e2e-system"
SYSTEM_CHROOT_PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin

system_ssh_packages() {
  echo "openssh-server,sudo,python3,python3-yaml"
}

system_chroot() {
  local rootfs="$1"
  shift
  chroot "$rootfs" /usr/bin/env PATH="$SYSTEM_CHROOT_PATH" "$@"
}

install_system_login() {
  local rootfs="$1" login="$2" pubkey="$3"
  banner "creating the running-system SSH login $login (test harness only)"
  system_chroot "$rootfs" useradd --create-home --shell /bin/bash "$login"
  install -d -m0700 "$rootfs/home/$login/.ssh"
  install -m0600 "$pubkey" "$rootfs/home/$login/.ssh/authorized_keys"
  system_chroot "$rootfs" chown -R "$login:$login" "/home/$login/.ssh"
  printf '%s ALL=(ALL) NOPASSWD: ALL\n' "$login" > "$rootfs/etc/sudoers.d/lim-e2e-login"
  chmod 0440 "$rootfs/etc/sudoers.d/lim-e2e-login"
  install -d "$rootfs/etc/network/interfaces.d"
  printf 'auto eth0\niface eth0 inet dhcp\n' > "$rootfs/etc/network/interfaces.d/eth0"
}

install_system_onion() {
  local rootfs="$1" work_dir="$2" network_conf="$3"
  banner "publishing the running system's sshd as a test-only onion service"
  install -d "$work_dir/system-onion-keygen"
  generate_onion_keys "$rootfs/$SYSTEM_ONION_DIR" "$work_dir/system-onion-keygen"
  system_chroot "$rootfs" chown -R debian-tor:debian-tor "/$SYSTEM_ONION_DIR"
  printf 'HiddenServiceDir /%s\nHiddenServicePort 22 127.0.0.1:22\n' "$SYSTEM_ONION_DIR" \
    >> "$rootfs/etc/tor/torrc"
  append_test_network_conf "$rootfs/etc/tor/torrc" "$network_conf"
}

record_system_onion() {
  local rootfs="$1" image_env="$2"
  printf 'SYSTEM_ONION_ADDRESS=%s\n' "$(cat "$rootfs/$SYSTEM_ONION_DIR/hostname")" >> "$image_env"
}
