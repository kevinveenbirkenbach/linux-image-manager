#!/bin/bash

banner() { printf "\n========== %s ==========\n" "$1"; }

release_image_devices() {
  local mnt="$1" mapper="$2" loop="$3"
  mountpoint -q "$mnt" && umount -R "$mnt"
  [ -e "/dev/mapper/$mapper" ] && cryptsetup close "$mapper"
  [ -n "$loop" ] && losetup -d "$loop"
}

append_test_network_conf() {
  local torrc="$1" network_conf="$2"
  if [ -n "$network_conf" ]; then
    banner "wiring the image to a private (chutney) Tor network"
    cat "$network_conf" >> "$torrc"
  fi
}

generate_onion_keys() {
  local onion_dir="$1" work_dir="$2" keygen_pid
  banner "generating onion keys offline"
  install -d -m0700 "$onion_dir"
  : > "$work_dir/keygen-torrc"
  tor -f "$work_dir/keygen-torrc" --DisableNetwork 1 \
      --DataDirectory "$work_dir/keygen-data" \
      --HiddenServiceDir "$onion_dir" \
      --HiddenServicePort "22 127.0.0.1:22" \
      --SocksPort 0 --RunAsDaemon 0 --Log "notice stderr" &
  keygen_pid=$!
  for _ in $(seq 1 30); do
    [ -s "$onion_dir/hostname" ] && break
    sleep 1
  done
  if ! kill "$keygen_pid" 2>/dev/null; then
    echo "Onion keygen tor (pid $keygen_pid) had already exited" >&2
  fi
}

write_boot_ok_service() {
  local rootfs="$1" marker="$2"
  cat > "$rootfs/etc/systemd/system/lim-boot-ok.service" <<EOF
[Unit]
Description=Signal a successful LUKS-unlock boot to the serial console
After=multi-user.target
[Service]
Type=oneshot
ExecStartPre=/bin/dmesg --console-level emerg
ExecStart=/bin/sh -c 'echo $marker > /dev/console'
[Install]
WantedBy=multi-user.target
EOF
}

luks_format_image() {
  local loop="$1" passphrase="$2"
  printf '%s' "$passphrase" | cryptsetup luksFormat --type luks2 --batch-mode \
    --pbkdf-memory 262144 "$loop" -
}

open_luks_volume() {
  local loop="$1" mapper="$2" passphrase="$3"
  printf '%s' "$passphrase" | cryptsetup open "$loop" "$mapper" -
  mkfs.ext4 -q "/dev/mapper/$mapper"
}

copy_rootfs_into_volume() {
  local rootfs="$1" mnt="$2" mapper="$3"
  banner "copying the rootfs into the encrypted volume"
  mkdir -p "$mnt"
  mount "/dev/mapper/$mapper" "$mnt"
  cp -a "$rootfs/." "$mnt/"
}

export_boot_files() {
  local kernel="$1" initramfs="$2" boot_dir="$3" work_dir="$4"
  [ -n "$kernel" ] || { echo "No kernel image in $boot_dir" >&2; exit 1; }
  [ -n "$initramfs" ] || { echo "No initramfs in $boot_dir" >&2; exit 1; }
  echo "Using kernel $kernel and initramfs $initramfs"
  cp "$kernel" "$work_dir/kernel"
  cp "$initramfs" "$work_dir/initramfs"
}

close_image_volume() {
  local mnt="$1" mapper="$2" loop="$3"
  sync
  umount -R "$mnt"
  cryptsetup close "$mapper"
  losetup -d "$loop"
}

write_image_env() {
  local work_dir="$1" luks_uuid="$2" mapper="$3" onion_address="$4" image="$5"
  banner "writing image.env"
  cat > "$work_dir/image.env" <<EOF
LUKS_UUID=$luks_uuid
MAPPER_NAME=$mapper
ONION_ADDRESS=$onion_address
IMAGE=$image
KERNEL=$work_dir/kernel
INITRAMFS=$work_dir/initramfs
EOF
  echo "Build complete. Onion address: $onion_address"
}
