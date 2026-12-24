#!/bin/sh
echo "mkinitcpio $*" >> /var/log/lim-e2e-tools.log
busybox sleep 2
busybox cp /var/log/lim-e2e-tools.log /boot/initramfs-linux.img
