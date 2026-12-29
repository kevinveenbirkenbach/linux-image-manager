#!/bin/bash
# Param: $1 folder of the new root

set -euo pipefail

debootstrap --variant=minbase --include=python3,initramfs-tools,linux-image-cloud-amd64 \
  --keyring=/usr/share/keyrings/debian-archive-keyring.gpg --force-check-gpg \
  stable "$1" http://deb.debian.org/debian
unshare --mount bash "${BASH_SOURCE[0]%/*}/in-root.sh" "$1" apt-get update
