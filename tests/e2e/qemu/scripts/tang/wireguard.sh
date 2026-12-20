#!/bin/bash

set -euo pipefail

MODE="${1:?set the mode: up or down}"
INTERFACE="${2:?set the WireGuard interface name}"

tunnel_up() {
  local port="$1" key_file="$2" guest_public="$3" host_cidr="$4" guest_ip="$5"
  ip link add "$INTERFACE" type wireguard
  wg set "$INTERFACE" listen-port "$port" private-key "$key_file" \
    peer "$guest_public" allowed-ips "$guest_ip/32"
  ip address add "$host_cidr" dev "$INTERFACE"
  ip link set "$INTERFACE" up
}

case "$MODE" in
  up)
    tunnel_up "${3:?set the listen port}" "${4:?set the private key file}" \
      "${5:?set the guest public key}" "${6:?set the host address with prefix}" \
      "${7:?set the guest address}"
    ;;
  down)
    ip link del "$INTERFACE"
    ;;
  *)
    echo "Unknown mode $MODE: use up or down" >&2
    exit 2
    ;;
esac
