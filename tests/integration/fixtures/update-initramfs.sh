#!/bin/bash
set -euo pipefail

initrd="$(cat /etc/lim-it-initrd)"
install -m 0644 /srv/lim-it/listing "$initrd"
echo "fake update-initramfs: wrote $initrd from /srv/lim-it/listing"
