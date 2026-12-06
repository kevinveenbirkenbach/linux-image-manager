#!/bin/bash

set -euo pipefail

export DM_DISABLE_UDEV=1

pacman-key --init
pacman-key --populate archlinux
pacman -Sy --noconfirm --needed archlinux-keyring
pacman -Su --noconfirm --needed arch-install-scripts cryptsetup e2fsprogs tor

exec bash "$(dirname "${BASH_SOURCE[0]}")/arch.sh"
